# Real-time комната урока: обновления без перезагрузки, синхронизация вкладок.
# Используется Flask-SocketIO, namespace /lesson.

from __future__ import annotations

import logging
import json
import math
from collections import deque
from contextlib import contextmanager
from threading import RLock, local
from time import monotonic, thread_time, time
from typing import Any
from uuid import uuid4

logger = logging.getLogger(__name__)

# lesson_id -> { user_id: { 'sid': str, 'tab': str, 'role': 'teacher'|'student'|'parent', 'name': str } }
_lesson_presence: dict[int, dict[int, dict[str, Any]]] = {}
_live_strokes: dict[int, dict[str, dict[str, Any]]] = {}
_live_strokes_lock = RLock()
_live_stroke_terminals: dict[tuple[int, str], float] = {}
_LIVE_STROKE_TTL_SECONDS = 30
_LIVE_STROKE_MAX_POINTS = 8192
_LIVE_STROKE_MAX_POINTS_PER_PACKET = 128
_LIVE_STROKE_MAX_PER_LESSON = 32
_LIVE_STROKE_MAX_TOTAL = 256
_LIVE_STROKE_MAX_TOTAL_POINTS = 65536
_lesson_board_strokes: dict[int, dict[str, dict[str, Any]]] = {}
_lesson_board_cache_revisions: dict[int, int] = {}
_lesson_camera_state: dict[int, dict[str, Any]] = {}
_lesson_room_ui: dict[int, dict[str, dict[str, Any]]] = {}
_lesson_code_state: dict[int, dict[str, Any]] = {}
_lesson_code_cursor_emit_at: dict[str, float] = {}
_lesson_code_line_ping_emit_at: dict[str, float] = {}
_lesson_code_update_emit_at: dict[str, float] = {}
_lesson_pointer_emit_at: dict[str, float] = {}
_lesson_laser_emit_at: dict[str, float] = {}
_lesson_control_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_lesson_operation_locks: dict[int, RLock] = {}
_lesson_board_lock_state = local()
_pointer_colors = ('#4f46e5', '#0f766e', '#c2410c', '#be123c', '#7c3aed', '#0369a1')


_lesson_board_pages: dict[int, list[dict[str, Any]]] = {}
_lesson_board_active_page: dict[int, str] = {}
_lesson_board_update_sequences: dict[int, dict[str, int]] = {}
_BOARD_UPDATE_SEQUENCE_TTL_SECONDS = 24 * 60 * 60

# Phase 1 Sync Protocol: Soft locks (lease), op-log ring buffer, op_id idempotency.
_OBJECT_LOCK_TTL_SECONDS = 2.5
_BOARD_OPLOG_MAX_ENTRIES = 400
_BOARD_OP_ID_CACHE_MAX = 1024
_BOARD_CAMERA_MIN_SCALE = 0.2
_BOARD_CAMERA_MAX_SCALE = 4.0
_lesson_object_locks: dict[int, dict[str, dict[str, Any]]] = {}
_lesson_object_locks_lock = RLock()
_lesson_board_op_log: dict[int, deque[dict[str, Any]]] = {}
_lesson_board_op_log_lock = RLock()
_lesson_board_op_ids: dict[int, dict[str, int]] = {}
_lesson_board_op_id_order: dict[int, deque[str]] = {}


def _board_oplog_key(lesson_id: int) -> str:
    return f"boostudy:board:{lesson_id}:oplog"


def _prune_expired_object_locks(lesson_id: int, now: float | None = None) -> dict[str, dict[str, Any]]:
    ts = monotonic() if now is None else now
    with _lesson_object_locks_lock:
        locks = _lesson_object_locks.get(lesson_id)
        if not locks:
            return {}
        expired = [obj_id for obj_id, info in locks.items() if float(info.get("expires_at") or 0) <= ts]
        for obj_id in expired:
            locks.pop(obj_id, None)
        if not locks:
            _lesson_object_locks.pop(lesson_id, None)
            return {}
        return locks


def _acquire_object_locks(
    lesson_id: int,
    object_ids: list[str],
    user_id: int,
    name: str,
    sid: str,
    drag_id: str,
    now: float | None = None,
) -> tuple[list[str], list[dict[str, Any]], float]:
    ts = monotonic() if now is None else now
    expires_at = ts + _OBJECT_LOCK_TTL_SECONDS
    granted: list[str] = []
    denied: list[dict[str, Any]] = []
    with _lesson_object_locks_lock:
        locks = _prune_expired_object_locks(lesson_id, ts)
        if not locks and lesson_id not in _lesson_object_locks:
            locks = _lesson_object_locks.setdefault(lesson_id, {})
        for raw_id in object_ids:
            obj_id = str(raw_id or "")[:120]
            if not obj_id:
                continue
            current = locks.get(obj_id)
            if current and int(current.get("user_id") or 0) != int(user_id):
                denied.append({
                    "id": obj_id,
                    "user_id": current.get("user_id"),
                    "name": current.get("name") or "Участник",
                    "expires_at": int(time() * 1000) + max(0, int((float(current.get("expires_at") or ts) - ts) * 1000)),
                })
                continue
            locks[obj_id] = {
                "user_id": int(user_id),
                "name": str(name or "Участник")[:80],
                "sid": sid,
                "drag_id": str(drag_id or "")[:96],
                "expires_at": expires_at,
            }
            granted.append(obj_id)
        if not locks:
            _lesson_object_locks.pop(lesson_id, None)
    expires_at_ms = int((time() + _OBJECT_LOCK_TTL_SECONDS) * 1000)
    return granted, denied, expires_at_ms


def _release_object_locks(
    lesson_id: int,
    user_id: int,
    object_ids: list[str] | None = None,
    drag_id: str | None = None,
    sid: str | None = None,
) -> list[str]:
    released: list[str] = []
    with _lesson_object_locks_lock:
        locks = _lesson_object_locks.get(lesson_id)
        if not locks:
            return []
        target_set = {str(oid) for oid in object_ids} if object_ids is not None else None
        for obj_id, info in list(locks.items()):
            if int(info.get("user_id") or 0) != int(user_id):
                continue
            if sid and info.get("sid") and info.get("sid") != sid:
                continue
            if target_set is not None and obj_id not in target_set:
                continue
            if drag_id and info.get("drag_id") and info.get("drag_id") != drag_id:
                continue
            locks.pop(obj_id, None)
            released.append(obj_id)
        if not locks:
            _lesson_object_locks.pop(lesson_id, None)
    return released


def _object_lock_owner(lesson_id: int, object_id: str, now: float | None = None) -> dict[str, Any] | None:
    ts = monotonic() if now is None else now
    with _lesson_object_locks_lock:
        locks = _prune_expired_object_locks(lesson_id, ts)
        entry = locks.get(str(object_id))
        return dict(entry) if entry else None


def _renew_object_lock(lesson_id: int, object_id: str, user_id: int, drag_id: str, now: float | None = None) -> None:
    ts = monotonic() if now is None else now
    with _lesson_object_locks_lock:
        locks = _lesson_object_locks.get(lesson_id)
        if not locks:
            return
        entry = locks.get(str(object_id))
        if entry and int(entry.get("user_id") or 0) == int(user_id):
            if not drag_id or not entry.get("drag_id") or entry.get("drag_id") == drag_id:
                entry["expires_at"] = ts + _OBJECT_LOCK_TTL_SECONDS


def _record_board_op(lesson_id: int, revision: int, op_type: str, payload: dict[str, Any]) -> None:
    if not revision or revision <= 0:
        return
    entry = {
        "rev": int(revision),
        "op": str(op_type),
        "layer": str(payload.get("layer") or "student"),
        "data": payload,
        "ts": int(time() * 1000),
    }
    with _lesson_board_op_log_lock:
        log = _lesson_board_op_log.setdefault(lesson_id, deque(maxlen=_BOARD_OPLOG_MAX_ENTRIES))
        log.append(entry)
    try:
        from app.runtime_state import get_redis_client
        client = get_redis_client()
        if client is not None:
            key = _board_oplog_key(lesson_id)
            serialized = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
            pipe = client.pipeline(transaction=False)
            pipe.rpush(key, serialized)
            pipe.ltrim(key, -_BOARD_OPLOG_MAX_ENTRIES, -1)
            pipe.expire(key, int(LESSON_CACHE_TTL))
            pipe.execute()
    except Exception:
        pass


def _get_board_ops_since(lesson_id: int, since_revision: int, current_revision: int, include_teacher: bool) -> list[dict[str, Any]] | None:
    if since_revision <= 0 or current_revision < since_revision:
        return None
    if current_revision == since_revision:
        return []
    entries: list[dict[str, Any]] = []
    with _lesson_board_op_log_lock:
        mem_log = _lesson_board_op_log.get(lesson_id)
        if mem_log:
            entries = list(mem_log)
    if not entries:
        try:
            from app.runtime_state import get_redis_client
            client = get_redis_client()
            if client is not None:
                raw_items = client.lrange(_board_oplog_key(lesson_id), -_BOARD_OPLOG_MAX_ENTRIES, -1) or []
                for raw in raw_items:
                    if isinstance(raw, bytes):
                        raw = raw.decode("utf-8", errors="ignore")
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict) and "rev" in parsed:
                        entries.append(parsed)
                if entries:
                    with _lesson_board_op_log_lock:
                        _lesson_board_op_log[lesson_id] = deque(entries, maxlen=_BOARD_OPLOG_MAX_ENTRIES)
        except Exception:
            return None
    if not entries:
        return None
    oldest_rev = int(entries[0].get("rev") or 0)
    # Require contiguous coverage from since_revision + 1 through current_revision
    if since_revision < oldest_rev - 1:
        return None
    filtered = [
        entry for entry in entries
        if int(entry.get("rev") or 0) > since_revision
        and (include_teacher or entry.get("layer") != "teacher")
    ]
    return filtered


def _lookup_board_op_id(lesson_id: int, op_id: str) -> int | None:
    if not op_id:
        return None
    with _lesson_board_op_log_lock:
        mapping = _lesson_board_op_ids.get(lesson_id)
        if mapping and op_id in mapping:
            return mapping[op_id]
    return None


def _remember_board_op_id(lesson_id: int, op_id: str, revision: int) -> None:
    if not op_id:
        return
    with _lesson_board_op_log_lock:
        mapping = _lesson_board_op_ids.setdefault(lesson_id, {})
        order = _lesson_board_op_id_order.setdefault(lesson_id, deque())
        if op_id in mapping:
            mapping[op_id] = int(revision)
            return
        mapping[op_id] = int(revision)
        order.append(op_id)
        while len(order) > _BOARD_OP_ID_CACHE_MAX:
            stale = order.popleft()
            mapping.pop(stale, None)


class BoardMutationLockError(RuntimeError):
    """Raised when a shared board mutation cannot be safely serialized."""


@contextmanager
def _lesson_board_mutation_lock(lesson_id: int):
    """Serialize board snapshots across local threads and workers."""
    lesson_id = int(lesson_id)
    lock_key = f"boostudy:board:{lesson_id}:mutation_lock"
    local_lock = _lesson_operation_locks.setdefault(lesson_id, RLock())
    with local_lock:
        held = getattr(_lesson_board_lock_state, "held", None)
        if held is None:
            held = {}
            _lesson_board_lock_state.held = held
        if lock_key in held:
            held[lock_key] += 1
            try:
                yield
            finally:
                held[lock_key] -= 1
            return

        from app.runtime_state import get_redis_client, is_single_process_mode

        redis_lock = None
        redis_client = get_redis_client()
        if redis_client is not None:
            redis_lock = redis_client.lock(lock_key, timeout=60, blocking_timeout=10)
            try:
                acquired = redis_lock.acquire(blocking=True)
            except Exception:
                if not is_single_process_mode():
                    raise BoardMutationLockError("Could not acquire the distributed whiteboard lock") from None
                logger.exception("Falling back to the local whiteboard lock for lesson %s", lesson_id)
                redis_lock = None
            else:
                if not acquired:
                    raise BoardMutationLockError(f"Timed out acquiring whiteboard lock for lesson {lesson_id}")

        held[lock_key] = 1
        try:
            yield
        finally:
            held.pop(lock_key, None)
            if redis_lock is not None:
                try:
                    redis_lock.release()
                except Exception:
                    logger.exception("Could not release whiteboard lock for lesson %s", lesson_id)


def _room(lesson_id: int) -> str:
    return f"lesson:{lesson_id}"


def _teacher_room(lesson_id: int) -> str:
    return f"lesson:{lesson_id}:teachers"


def _board_update_sequence_key(lesson_id: int) -> str:
    return f"boostudy:board:{lesson_id}:client_update_sequences"


def _board_update_sequence_field(user_id: int, client_id: str, stroke_id: str) -> str:
    return json.dumps([str(user_id), client_id, stroke_id], ensure_ascii=False, separators=(",", ":"))


def _get_board_update_sequence(lesson_id: int, field: str) -> int:
    from app.runtime_state import get_redis_client, is_single_process_mode

    client = get_redis_client()
    if client is not None:
        try:
            value = client.hget(_board_update_sequence_key(lesson_id), field)
            return int(value or 0)
        except Exception as exc:
            if not is_single_process_mode():
                raise BoardMutationLockError("Could not read the whiteboard update sequence") from exc
    elif not is_single_process_mode():
        raise BoardMutationLockError("Could not read the whiteboard update sequence")

    return int(_lesson_board_update_sequences.get(lesson_id, {}).get(field, 0))


def _set_board_update_sequence(lesson_id: int, field: str, sequence: int) -> None:
    from app.runtime_state import get_redis_client, is_single_process_mode

    client = get_redis_client()
    if client is not None:
        try:
            pipeline = client.pipeline(transaction=False)
            pipeline.hset(_board_update_sequence_key(lesson_id), field, sequence)
            pipeline.expire(_board_update_sequence_key(lesson_id), _BOARD_UPDATE_SEQUENCE_TTL_SECONDS)
            pipeline.execute()
            return
        except Exception as exc:
            if not is_single_process_mode():
                raise BoardMutationLockError("Could not save the whiteboard update sequence") from exc
    elif not is_single_process_mode():
        raise BoardMutationLockError("Could not save the whiteboard update sequence")

    sequences = _lesson_board_update_sequences.setdefault(lesson_id, {})
    sequences[field] = sequence
    while len(sequences) > 4096:
        sequences.pop(next(iter(sequences)))


def _student_room(lesson_id: int) -> str:
    return f"lesson:{lesson_id}:students"


LESSON_CACHE_TTL = 7 * 86400  # 7 days


def _code_state_key(lesson_id: int, page_id: str | None = None) -> str:
    if page_id:
        return f"boostudy:lesson:{lesson_id}:page:{page_id}:code_state"
    return f"boostudy:lesson:{lesson_id}:code_state"


def _get_code_state_cache(lesson_id: int, page_id: str | None = None) -> dict[str, Any] | None:
    if page_id:
        return _lesson_code_state.get((lesson_id, str(page_id)))
    return _lesson_code_state.get((lesson_id, None)) or _lesson_code_state.get(lesson_id)


def _set_code_state_cache(lesson_id: int, state_or_page: Any, state: dict[str, Any] | None = None, page_id: str | None = None) -> None:
    if state is None and isinstance(state_or_page, dict):
        actual_state = state_or_page
        actual_page = page_id
    elif isinstance(state, dict):
        actual_page = state_or_page
        actual_state = state
    else:
        actual_state = state_or_page if isinstance(state_or_page, dict) else (state or {})
        actual_page = page_id or (state_or_page if isinstance(state_or_page, str) else None)

    _lesson_code_state[(lesson_id, str(actual_page) if actual_page else None)] = actual_state
    if not actual_page or str(actual_page) == 'page_1':
        _lesson_code_state[lesson_id] = actual_state


def _board_state_key(lesson_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:board_state"


def _board_revision_key(lesson_id: int) -> str:
    return f"boostudy:board:{lesson_id}:rev"


def _board_stroke_updates_key(lesson_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:board_stroke_updates"


def _board_active_page_key(lesson_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:board_active_page"


def _board_page_ids_key(lesson_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:board_page_ids"


def _board_page_ids(pages: list[dict[str, Any]]) -> list[str]:
    page_ids = [
        str(page.get("id"))
        for page in pages
        if isinstance(page, dict) and page.get("id")
    ]
    return page_ids or ["page_1"]


def _redis_text(value: Any) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _merge_redis_board_updates(lesson_id: int, client, strokes: dict[str, dict[str, Any]]) -> None:
    active_page = client.get(_board_active_page_key(lesson_id))
    if active_page is not None:
        _lesson_board_active_page[lesson_id] = _redis_text(active_page)
    for raw_id, raw_stroke in client.hgetall(_board_stroke_updates_key(lesson_id)).items():
        stroke_id = _redis_text(raw_id)
        stroke = json.loads(raw_stroke)
        if isinstance(stroke, dict):
            strokes[stroke_id] = stroke


def _board_order_index(stroke: dict[str, Any] | None) -> int | None:
    value = stroke.get("board_order_index") if isinstance(stroke, dict) else None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _board_stroke_order_index(strokes: dict[str, Any], stroke_id: str, page_id: str) -> int:
    position = 0
    for current_id, stroke in strokes.items():
        if not isinstance(stroke, dict) or str(stroke.get("page_id") or "page_1") != page_id:
            continue
        if str(current_id) == str(stroke_id):
            explicit_index = _board_order_index(stroke)
            return explicit_index if explicit_index is not None else position
        position += 1
    return position


def _next_board_stroke_order_index(
    strokes: dict[str, Any], page_id: str, *, exclude_id: str | None = None,
) -> int:
    page_count = 0
    max_index = -1
    for stroke_id, stroke in strokes.items():
        if str(stroke_id) == str(exclude_id or "") or not isinstance(stroke, dict):
            continue
        if str(stroke.get("page_id") or "page_1") != page_id:
            continue
        page_count += 1
        index = _board_order_index(stroke)
        if index is not None:
            max_index = max(max_index, index)
    return max(page_count, max_index + 1)


def _cache_board_page_ids(lesson_id: int, pages: list[dict[str, Any]]) -> None:
    from app.runtime_state import set_json

    set_json(_board_page_ids_key(lesson_id), _board_page_ids(pages), ttl_seconds=LESSON_CACHE_TTL)


def _room_ui_key(lesson_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:room_ui"


def _presence_key(lesson_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:presence"


def _connections_key(lesson_id: int, user_id: int) -> str:
    return f"boostudy:lesson:{lesson_id}:connections:{user_id}"


def _prune_stale_connections(lesson_id: int) -> list[dict[str, Any]]:
    presence, _ = _prune_stale_connections_with_status(lesson_id)
    return presence


def _prune_stale_connections_with_status(lesson_id: int) -> tuple[list[dict[str, Any]], bool]:
    from app.runtime_state import hgetall_json, smembers, srem, scard, hdel, is_connection_lease_active
    all_users = hgetall_json(_presence_key(lesson_id))
    if not all_users:
        return list(_lesson_presence.get(lesson_id, {}).values()), False

    modified = False
    for uid_str in list(all_users.keys()):
        if not str(uid_str).isdigit():
            continue
        uid = int(uid_str)
        conn_sids = smembers(_connections_key(lesson_id, uid))
        if conn_sids:
            for sid in conn_sids:
                if not is_connection_lease_active(sid):
                    srem(_connections_key(lesson_id, uid), sid)
                    modified = True
            rem = scard(_connections_key(lesson_id, uid))
            if rem == 0:
                hdel(_presence_key(lesson_id), uid_str)
                all_users.pop(uid_str, None)
                if lesson_id in _lesson_presence:
                    _lesson_presence[lesson_id].pop(uid, None)
                modified = True
        else:
            hdel(_presence_key(lesson_id), uid_str)
            all_users.pop(uid_str, None)
            if lesson_id in _lesson_presence:
                _lesson_presence[lesson_id].pop(uid, None)
            modified = True

    if modified and lesson_id in _lesson_presence:
        current_uids = {int(k) for k in all_users.keys() if str(k).isdigit()}
        for stale_uid in list(_lesson_presence[lesson_id].keys()):
            if stale_uid not in current_uids:
                _lesson_presence[lesson_id].pop(stale_uid, None)
    return list(all_users.values()), modified


def _register_user_presence(lesson_id: int, user_id: int, sid: str, presence_info: dict[str, Any]) -> list[dict[str, Any]]:
    from app.runtime_state import sadd, hset_json, set_connection_lease
    set_connection_lease(sid, {"user_id": user_id, "lesson_id": lesson_id}, ttl_seconds=30)
    sadd(_connections_key(lesson_id, user_id), sid, ttl_seconds=LESSON_CACHE_TTL)
    hset_json(_presence_key(lesson_id), str(user_id), presence_info, ttl_seconds=LESSON_CACHE_TTL)
    _lesson_presence.setdefault(lesson_id, {})[user_id] = presence_info
    return _prune_stale_connections(lesson_id)


def _unregister_user_presence(lesson_id: int, user_id: int, sid: str) -> tuple[list[dict[str, Any]], bool]:
    from app.runtime_state import srem, scard, hdel, delete_connection_lease
    delete_connection_lease(sid)
    srem(_connections_key(lesson_id, user_id), sid)
    rem_count = scard(_connections_key(lesson_id, user_id))
    if rem_count == 0:
        hdel(_presence_key(lesson_id), str(user_id))
        if lesson_id in _lesson_presence:
            _lesson_presence[lesson_id].pop(user_id, None)

    presence_list = _prune_stale_connections(lesson_id)
    return presence_list, len(presence_list) == 0


def _get_active_presence(lesson_id: int) -> list[dict[str, Any]]:
    return _prune_stale_connections(lesson_id)


def _get_all_room_ui(lesson_id: int) -> list[dict[str, Any]]:
    from app.runtime_state import hgetall_json
    redis_ui = hgetall_json(_room_ui_key(lesson_id))
    if redis_ui:
        _lesson_room_ui[lesson_id] = redis_ui
        return [value for key, value in redis_ui.items() if key != "tracer_restart"]
    return [value for key, value in _lesson_room_ui.get(lesson_id, {}).items() if key != "tracer_restart"]


def _save_room_ui_state(lesson_id: int, state_key: str, payload: dict[str, Any]) -> None:
    from app.runtime_state import hset_json
    _lesson_room_ui.setdefault(lesson_id, {})[state_key] = payload
    hset_json(_room_ui_key(lesson_id), state_key, payload, ttl_seconds=LESSON_CACHE_TTL)


def _remove_room_ui_state(lesson_id: int, state_key: str) -> None:
    from app.runtime_state import hdel
    _lesson_room_ui.setdefault(lesson_id, {}).pop(state_key, None)
    hdel(_room_ui_key(lesson_id), state_key)


def _get_room_ui_state(lesson_id: int, state_key: str) -> dict[str, Any] | None:
    from app.runtime_state import hget_json
    val = hget_json(_room_ui_key(lesson_id), state_key)
    if isinstance(val, dict):
        return val
    return _lesson_room_ui.get(lesson_id, {}).get(state_key)


def _remove_all_room_ui(lesson_id: int) -> None:
    from app.runtime_state import delete as redis_del
    _lesson_room_ui.pop(lesson_id, None)
    redis_del(_room_ui_key(lesson_id))


def _get_lesson_auth(lesson_id: int) -> tuple[Any, str | None]:
    """Returns (lesson, role) if authenticated user has access to lesson, else (None, None)."""
    try:
        from app.lessons.routes import _whiteboard_access
        return _whiteboard_access(int(lesson_id))
    except Exception:
        return None, None


def _get_banned_participants(lesson_id: int) -> list[dict[str, Any]]:
    try:
        from core.db_models import LessonParticipantBan, User
        from app.models import UserProfile, Student
        bans = (
            LessonParticipantBan.query.filter_by(lesson_id=int(lesson_id), is_active=True)
            .order_by(LessonParticipantBan.banned_at.desc())
            .all()
        )
        res = []
        for b in bans:
            u = User.query.get(b.user_id)
            name = ""
            if u:
                st = Student.query.filter_by(user_id=u.id).first()
                prof = UserProfile.query.filter_by(user_id=u.id).first()
                if st and st.name:
                    name = st.name
                elif prof:
                    name = f"{prof.first_name or ''} {prof.last_name or ''}".strip()
                if not name:
                    name = u.username or f"User #{b.user_id}"
            res.append({
                "user_id": b.user_id,
                "name": name or f"User #{b.user_id}",
                "banned_at": b.banned_at.isoformat() if b.banned_at else None,
                "reason": getattr(b, "reason", None) or "Исключён преподавателем",
            })
        return res
    except Exception as e:
        logger.warning("_get_banned_participants error for lesson %s: %s", lesson_id, e)
        return []


def _presence_payload(lesson_id: int, presence_list: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    if presence_list is None:
        presence_list = _prune_stale_connections(lesson_id)
    return {
        "lesson_id": int(lesson_id),
        "presence": presence_list,
        "banned": _get_banned_participants(lesson_id),
    }


def emit_lesson_presence(lesson_id: int) -> None:
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None) or globals().get("socketio")
        if sio:
            sio.emit(
                "lesson_presence",
                _presence_payload(lesson_id),
                room=_room(lesson_id),
                namespace="/lesson",
            )
    except Exception as e:
        logger.warning("emit_lesson_presence failed for lesson %s: %s", lesson_id, e)


def _load_cached_board_data(lesson_id: int) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    local_lock = _lesson_operation_locks.setdefault(int(lesson_id), RLock())
    with local_lock:
        return _load_cached_board_data_locked(int(lesson_id))


def _load_cached_board_data_locked(lesson_id: int) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    from app.runtime_state import get_json, get_redis_client

    redis_revision = None
    client = get_redis_client()
    if client is not None:
        try:
            raw_revision = client.get(_board_revision_key(lesson_id))
            if raw_revision is not None:
                redis_revision = int(raw_revision)
                if (
                    lesson_id in _lesson_board_strokes
                    and _lesson_board_cache_revisions.get(lesson_id) == redis_revision
                ):
                    return (
                        _lesson_board_strokes[lesson_id],
                        _lesson_board_pages.get(lesson_id) or [{"id": "page_1", "title": "Страница 1", "background": "dots"}],
                        _lesson_board_active_page.get(lesson_id) or "page_1",
                    )
        except Exception:
            redis_revision = None

    redis_board = get_json(_board_state_key(lesson_id))
    if isinstance(redis_board, dict) and ("strokes" in redis_board or "pages" in redis_board):
        strokes = dict(redis_board.get("strokes") or {})
        pages = list(redis_board.get("pages") or [{"id": "page_1", "title": "Страница 1", "background": "dots"}])
        active = str(redis_board.get("active_page_id") or "page_1")
        _cache_board_page_ids(lesson_id, pages)
        _lesson_board_strokes[lesson_id] = strokes
        _lesson_board_pages[lesson_id] = pages
        _lesson_board_active_page[lesson_id] = active
        if client is not None:
            _merge_redis_board_updates(lesson_id, client, strokes)
        if redis_revision is not None:
            _lesson_board_cache_revisions[lesson_id] = redis_revision
        return strokes, pages, _lesson_board_active_page.get(lesson_id) or active

    if lesson_id not in _lesson_board_strokes:
        _lesson_board_strokes[lesson_id] = {}
        _lesson_board_pages[lesson_id] = [{"id": "page_1", "title": "Страница 1", "background": "dots"}]
        _lesson_board_active_page[lesson_id] = "page_1"

        def _fetch_board():
            from app.models import Lesson
            lesson = Lesson.query.get(lesson_id)
            if lesson:
                from app.lessons.routes import _lesson_studio_state
                state = _lesson_studio_state(lesson)
                board = state.get("board") or {}
                strokes = board.get("strokes") or []
                for s in strokes:
                    if isinstance(s, dict):
                        sid = str(s.get("id") or s.get("stroke_id") or len(_lesson_board_strokes[lesson_id]))
                        _lesson_board_strokes[lesson_id][sid] = s
                pages = board.get("pages")
                if isinstance(pages, list) and pages:
                    _lesson_board_pages[lesson_id] = pages
                active = board.get("active_page_id")
                if active:
                    _lesson_board_active_page[lesson_id] = str(active)
                tombstones = board.get("tombstones") or []
                if isinstance(tombstones, list) and tombstones:
                    _record_stroke_tombstones(lesson_id, [str(t) for t in tombstones])
                rev = int(board.get("revision") or 0)
                from app.runtime_state import get_redis_client, _state_lock, _memory_store
                client = get_redis_client()
                cache_revision = rev
                if client is not None:
                    try:
                        revision_key = _board_revision_key(lesson_id)
                        cur_rev = client.get(revision_key)
                        if cur_rev is None or int(cur_rev) < rev:
                            client.set(revision_key, rev)
                            cur_rev = rev
                        cache_revision = max(rev, int(cur_rev or 0))
                    except Exception:
                        pass
                _lesson_board_cache_revisions[lesson_id] = cache_revision
                with _state_lock:
                    mem_rev = int(_memory_store.get(f"boostudy:board:{lesson_id}:rev") or 0)
                    if mem_rev < rev:
                        _memory_store[f"boostudy:board:{lesson_id}:rev"] = rev

        try:
            from flask import current_app
            if not current_app and _flask_app:
                with _flask_app.app_context():
                    _fetch_board()
            else:
                _fetch_board()
        except Exception as e:
            logger.warning("Error loading cached board data for lesson %s: %s", lesson_id, e)
    if client is not None:
        try:
            _merge_redis_board_updates(lesson_id, client, _lesson_board_strokes[lesson_id])
            if not isinstance(redis_board, dict):
                _sync_cached_board_to_redis(lesson_id)
        except Exception as e:
            logger.warning("Error merging incremental board cache for lesson %s: %s", lesson_id, e)
    return (
        _lesson_board_strokes[lesson_id],
        _lesson_board_pages.get(lesson_id) or [{"id": "page_1", "title": "Страница 1", "background": "dots"}],
        _lesson_board_active_page.get(lesson_id) or "page_1",
    )


def _sync_cached_board_to_redis(lesson_id: int) -> None:
    from app.runtime_state import get_redis_client, set_json
    try:
        with _lesson_board_mutation_lock(lesson_id):
            pages = _lesson_board_pages.get(lesson_id) or [{"id": "page_1", "title": "Страница 1", "background": "dots"}]
            active_page_id = _lesson_board_active_page.get(lesson_id) or "page_1"
            board_state = {
                "strokes": _lesson_board_strokes.get(lesson_id, {}),
                "pages": pages,
                "active_page_id": active_page_id,
            }
            client = get_redis_client()
            if client is None:
                set_json(_board_state_key(lesson_id), board_state, ttl_seconds=LESSON_CACHE_TTL)
                _cache_board_page_ids(lesson_id, pages)
                return

            revision = int(_lesson_board_cache_revisions.get(lesson_id) or _get_db_board_revision(lesson_id))
            script = """
                local revision = redis.call('GET', KEYS[4])
                if not revision then
                    revision = ARGV[4]
                    redis.call('SET', KEYS[4], revision)
                end
                redis.call('SETEX', KEYS[1], tonumber(ARGV[1]), ARGV[2])
                redis.call('SETEX', KEYS[2], tonumber(ARGV[1]), ARGV[3])
                redis.call('DEL', KEYS[3])
                redis.call('SETEX', KEYS[5], tonumber(ARGV[1]), ARGV[5])
                redis.call('EXPIRE', KEYS[4], tonumber(ARGV[1]))
                return revision
            """
            revision = int(client.eval(
                script,
                5,
                _board_state_key(lesson_id),
                _board_active_page_key(lesson_id),
                _board_stroke_updates_key(lesson_id),
                _board_revision_key(lesson_id),
                _board_page_ids_key(lesson_id),
                int(LESSON_CACHE_TTL),
                json.dumps(board_state, ensure_ascii=False, separators=(",", ":")),
                active_page_id,
                revision,
                json.dumps(_board_page_ids(pages), ensure_ascii=False, separators=(",", ":")),
            ))
            _lesson_board_cache_revisions[lesson_id] = revision
    except Exception as e:
        logger.warning("Error syncing board state to Redis for lesson %s: %s", lesson_id, e)


def _load_cached_board_strokes(lesson_id: int) -> dict[str, Any]:
    return _load_cached_board_data(lesson_id)[0]


def import_room_board_pages(lesson_id: int, imported_pages: list[dict[str, Any]], user_id: int) -> tuple[dict[str, Any], int]:
    """Add validated whiteboard import pages to the active Lesson OS board."""
    from flask import current_app
    from app.models import LessonWhiteboard, db

    prepared_pages = []
    prepared_strokes = {}
    for page in imported_pages:
        page_id = str(page["id"])
        prepared_pages.append({"id": page_id, "title": str(page.get("title") or "Страница"), "background": "dots"})
        for object_index, item in enumerate(page.get("objects") or []):
            kind = item.get("type")
            data = item.get("data") or {}
            x, y = float(item["x"]), float(item["y"])
            width, height = float(item["width"]), float(item["height"])
            corners = [{"x": x, "y": y}, {"x": x + width, "y": y + height}]
            stroke = {
                "id": str(item["id"]), "page_id": page_id, "layer": "student",
                "userId": user_id, "color": str(data.get("color") or "#4f46e5"),
                "board_order_index": object_index,
                "points": corners,
            }
            if kind == "stroke":
                stroke.update({
                    "type": "stroke", "points": data.get("points") or corners,
                    "brush": "ballpoint", "width": float(data.get("size") or 4),
                    "opacity": float(data.get("opacity") if data.get("opacity") is not None else 1),
                })
            elif kind == "shape" or kind == "frame":
                stroke.update({
                    "type": "shape", "shape": str(data.get("shape") or "rectangle"),
                    "width": 3, "fill": "none", "fillColor": str(data.get("fill") or stroke["color"]),
                })
            elif kind == "arrow":
                stroke.update({
                    "type": "connector", "shape": str(data.get("shape") or "arrow"),
                    "points": [data.get("start") or corners[0], data.get("end") or corners[1]], "width": 3,
                })
            elif kind == "text":
                stroke.update({
                    "type": "text", "points": [corners[0]],
                    "text": str(data.get("text") or data.get("label") or ""),
                    "fontSize": float(data.get("fontSize") or 20),
                })
            elif kind in {"sticky", "comment"}:
                stroke.update({
                    "type": "note", "text": str(data.get("text") or data.get("label") or ""),
                    "width": width, "height": height, "colorTheme": "yellow",
                })
            elif kind == "image":
                src = str(data.get("url") or data.get("data_url") or "")
                raster_data = src.lower().startswith((
                    "data:image/png;base64,", "data:image/jpeg;base64,",
                    "data:image/webp;base64,", "data:image/gif;base64,",
                ))
                if not (src.startswith("/") and not src.startswith("//")
                        or src.startswith(("https://", "http://")) or raster_data):
                    raise ValueError("У изображения нет безопасного адреса")
                stroke.update({"type": "image", "src": src, "name": str(data.get("name") or "Изображение")})
            elif kind == "file":
                url = str(data.get("url") or "")
                if not (url.startswith("/") and not url.startswith("//")
                        or url.startswith(("https://", "http://"))):
                    raise ValueError("У вложения нет безопасного адреса")
                mime_type = str(data.get("mime_type") or "")
                stroke.update({
                    "type": "widget", "widgetType": "pdf" if mime_type == "application/pdf" else "file",
                    "data": {"url": url, "name": str(data.get("name") or "Вложение"), "mime_type": mime_type},
                    "points": [corners[0], {"x": x + min(width, 360), "y": y + min(height, 160)}],
                })
            else:
                raise ValueError(f"Тип «{kind}» пока нельзя импортировать в комнату урока")
            prepared_strokes[stroke["id"]] = stroke

    with _lesson_board_mutation_lock(lesson_id):
        current_strokes, current_pages, _ = _load_cached_board_data(lesson_id)
        current_page_ids = {str(page.get("id")) for page in current_pages}
        if any(page["id"] in current_page_ids for page in prepared_pages):
            raise ValueError("Страница с таким ID уже существует")
        _lesson_board_strokes[lesson_id] = {**current_strokes, **prepared_strokes}
        _lesson_board_pages[lesson_id] = [*current_pages, *prepared_pages]
        _lesson_board_active_page[lesson_id] = prepared_pages[0]["id"]
        _next_board_revision(lesson_id)
        _sync_cached_board_to_redis(lesson_id)
        _persist_cached_board_strokes(lesson_id)

        db.session.expire_all()
        board = db.session.query(LessonWhiteboard).filter(LessonWhiteboard.lesson_id == lesson_id).first()
        document = (board.document_state if board else None) or {}
        persisted_ids = {str(page.get("id")) for page in document.get("pages") or []}
        if not all(page["id"] in persisted_ids for page in prepared_pages):
            raise RuntimeError("Импорт не сохранился в PostgreSQL")
        version = int(board.document_version or 0)

    socketio = getattr(current_app, "socketio", None)
    if socketio:
        all_strokes = list(_lesson_board_strokes[lesson_id].values())
        common = {"lesson_id": lesson_id, "pages": _lesson_board_pages[lesson_id],
                  "active_page_id": _lesson_board_active_page[lesson_id]}
        socketio.emit("board_snapshot", {**common, "strokes": all_strokes}, room=_teacher_room(lesson_id), namespace="/lesson")
        public_strokes = [stroke for stroke in all_strokes if stroke.get("layer") != "teacher"]
        socketio.emit("board_snapshot", {**common, "strokes": public_strokes}, room=_student_room(lesson_id), namespace="/lesson")
    return document, version


def _load_cached_board_pages(lesson_id: int) -> list[dict[str, Any]]:
    return _load_cached_board_data(lesson_id)[1]


def _load_board_page_ids(lesson_id: int) -> set[str]:
    from app.runtime_state import get_json

    cached_page_ids = get_json(_board_page_ids_key(lesson_id))
    if isinstance(cached_page_ids, list) and all(isinstance(page_id, str) and page_id for page_id in cached_page_ids):
        return set(cached_page_ids) or {"page_1"}
    pages = _load_cached_board_pages(lesson_id)
    _cache_board_page_ids(lesson_id, pages)
    return set(_board_page_ids(pages))


def _lesson_is_completed(lesson_id: int) -> bool:
    from app.models import Lesson, db

    status = db.session.query(Lesson.status).filter_by(lesson_id=int(lesson_id)).scalar()
    return status == "completed"


def _validate_live_stroke_permissions(control: dict[str, Any], page_id: str, role: str) -> None:
    from app.lessons.whiteboard_service import WhiteboardOperationError

    if role == "teacher":
        return
    if role == "parent":
        raise WhiteboardOperationError("Родитель может просматривать доску, но не изменять её")
    allowed_pages = control.get("allowed_page_ids") or []
    locked_pages = control.get("locked_page_ids") or []
    if (
        bool(control.get("board_locked"))
        or control.get("student_editing") is False
        or page_id in locked_pages
        or (allowed_pages and page_id not in allowed_pages)
    ):
        raise WhiteboardOperationError("Преподаватель пока не открыл редактирование этой страницы")


def _load_cached_board_active_page(lesson_id: int) -> str:
    return _load_cached_board_data(lesson_id)[2]


_lesson_board_tombstones: dict[int, set[str]] = {}


def _board_tombstones_key(lesson_id: int) -> str:
    return f"boostudy:board:{lesson_id}:tombstones"


def _is_stroke_tombstoned(lesson_id: int, stroke_id: str) -> bool:
    if not stroke_id:
        return False
    if stroke_id in _lesson_board_tombstones.get(lesson_id, set()):
        return True
    from app.runtime_state import smembers
    tombstones = smembers(_board_tombstones_key(lesson_id))
    if tombstones and stroke_id in tombstones:
        _lesson_board_tombstones.setdefault(lesson_id, set()).add(stroke_id)
        return True
    # If not in cache or Redis, verify durable database snapshot
    try:
        from app.models import Lesson
        lesson = Lesson.query.get(lesson_id)
        if lesson:
            from app.lessons.routes import _lesson_studio_state
            state = _lesson_studio_state(lesson)
            db_tombstones = set((state.get("board") or {}).get("tombstones") or [])
            if stroke_id in db_tombstones:
                _record_stroke_tombstones(lesson_id, [stroke_id])
                return True
    except Exception:
        pass
    return False


def _record_stroke_tombstones(lesson_id: int, stroke_ids: list[str]) -> None:
    if not stroke_ids:
        return
    _lesson_board_tombstones.setdefault(lesson_id, set()).update(str(s) for s in stroke_ids)
    from app.runtime_state import sadd
    sadd(_board_tombstones_key(lesson_id), *[str(s) for s in stroke_ids], ttl_seconds=LESSON_CACHE_TTL)


def _get_db_board_revision(lesson_id: int) -> int:
    try:
        from app.models import Lesson
        lesson = Lesson.query.get(lesson_id)
        if lesson:
            from app.lessons.routes import _lesson_studio_state
            state = _lesson_studio_state(lesson)
            return int((state.get("board") or {}).get("revision") or 0)
    except Exception:
        pass
    return 0


def _next_board_revision(lesson_id: int) -> int:
    from app.runtime_state import get_redis_client, _state_lock, _memory_store
    rev_key = _board_revision_key(lesson_id)
    client = get_redis_client()
    if client is not None:
        try:
            # Atomic init with nx=True so concurrent workers/restarts never reset revision backwards.
            if not client.exists(rev_key):
                base_rev = _get_db_board_revision(lesson_id)
                client.set(rev_key, base_rev, nx=True)
            rev = int(client.incr(rev_key))
            _lesson_board_cache_revisions[lesson_id] = max(_lesson_board_cache_revisions.get(lesson_id, 0), rev)
            return rev
        except Exception:
            pass
    with _state_lock:
        if rev_key not in _memory_store:
            base_rev = _get_db_board_revision(lesson_id)
            _memory_store[rev_key] = max(int(_lesson_board_cache_revisions.get(lesson_id) or 0), base_rev)
        cur = int(_memory_store.get(rev_key) or 0) + 1
        _memory_store[rev_key] = cur
        _lesson_board_cache_revisions[lesson_id] = cur
        return cur


def _commit_board_stroke_to_redis(lesson_id: int, stroke_id: str, stroke: dict[str, Any]) -> int:
    from app.runtime_state import get_redis_client

    client = get_redis_client()
    if client is None:
        revision = _next_board_revision(lesson_id)
        stroke["revision"] = revision
        _lesson_board_cache_revisions[lesson_id] = revision
        return revision

    revision_key = _board_revision_key(lesson_id)
    try:
        if not client.exists(revision_key):
            client.set(revision_key, _get_db_board_revision(lesson_id), nx=True)
        fallback_state_json = "{}"
        if not client.exists(_board_state_key(lesson_id)):
            fallback_state_json = json.dumps({
                "strokes": _lesson_board_strokes.get(lesson_id, {}),
                "pages": _lesson_board_pages.get(lesson_id) or [{"id": "page_1", "title": "Страница 1", "background": "dots"}],
                "active_page_id": _lesson_board_active_page.get(lesson_id) or "page_1",
            }, ensure_ascii=False, separators=(",", ":"))
        persisted_stroke_json = json.dumps(
            {key: value for key, value in stroke.items() if key != "revision"},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        script = """
            local raw = redis.call('GET', KEYS[1])
            if not raw then
                redis.call('SETEX', KEYS[1], tonumber(ARGV[3]), ARGV[4])
            end
            local revision = redis.call('INCR', KEYS[2])
            redis.call('HSET', KEYS[3], ARGV[1], ARGV[2])
            redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3]))
            redis.call('EXPIRE', KEYS[2], tonumber(ARGV[3]))
            redis.call('EXPIRE', KEYS[3], tonumber(ARGV[3]))
            return revision
        """
        revision = int(client.eval(
            script,
            3,
            _board_state_key(lesson_id),
            revision_key,
            _board_stroke_updates_key(lesson_id),
            stroke_id,
            persisted_stroke_json,
            int(LESSON_CACHE_TTL),
            fallback_state_json,
        ))
    except Exception as exc:
        logger.warning("Atomic whiteboard stroke update failed for lesson %s: %s", lesson_id, exc)
        raise BoardMutationLockError("Could not atomically update the shared whiteboard") from None

    stroke["revision"] = revision
    _lesson_board_cache_revisions[lesson_id] = revision
    return revision


def _board_stroke_payload_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (
        {key: value for key, value in left.items() if key != "revision"}
        == {key: value for key, value in right.items() if key != "revision"}
    )


def _current_board_revision(lesson_id: int) -> int:
    from app.runtime_state import get_redis_client, _memory_store

    redis_rev = 0
    client = get_redis_client()
    if client is not None:
        try:
            raw_revision = client.get(_board_revision_key(lesson_id))
            if raw_revision is not None:
                redis_rev = int(raw_revision)
        except Exception:
            pass
    mem_rev = int(_memory_store.get(_board_revision_key(lesson_id)) or 0)
    cache_rev = int(_lesson_board_cache_revisions.get(lesson_id) or 0)
    best = max(redis_rev, mem_rev, cache_rev)
    if best > 0:
        return best
    # Cold start / Redis eviction fallback: anchor to durable PG revision.
    db_rev = _get_db_board_revision(lesson_id)
    if db_rev > 0:
        _lesson_board_cache_revisions[lesson_id] = db_rev
    return db_rev


def _set_board_active_page_fast(lesson_id: int, page_id: str) -> int:
    from app.runtime_state import get_redis_client

    client = get_redis_client()
    if client is None:
        revision = _next_board_revision(lesson_id)
        _lesson_board_cache_revisions[lesson_id] = revision
        return revision

    revision_key = _board_revision_key(lesson_id)
    try:
        if not client.exists(revision_key):
            client.set(revision_key, _get_db_board_revision(lesson_id), nx=True)
        fallback_state_json = "{}"
        if not client.exists(_board_state_key(lesson_id)):
            fallback_state_json = json.dumps({
                "strokes": _lesson_board_strokes.get(lesson_id, {}),
                "pages": _lesson_board_pages.get(lesson_id) or [{"id": "page_1", "title": "Страница 1", "background": "dots"}],
                "active_page_id": page_id,
            }, ensure_ascii=False, separators=(",", ":"))
        script = """
            local raw = redis.call('GET', KEYS[1])
            if not raw then
                redis.call('SETEX', KEYS[1], tonumber(ARGV[2]), ARGV[3])
            end
            local previous_revision = tonumber(redis.call('GET', KEYS[2]) or '0')
            local revision = redis.call('INCR', KEYS[2])
            redis.call('SETEX', KEYS[3], tonumber(ARGV[2]), ARGV[1])
            redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
            redis.call('EXPIRE', KEYS[2], tonumber(ARGV[2]))
            return {previous_revision, revision}
        """
        result = client.eval(
            script,
            3,
            _board_state_key(lesson_id),
            revision_key,
            _board_active_page_key(lesson_id),
            page_id,
            int(LESSON_CACHE_TTL),
            fallback_state_json,
        )
        previous_revision, revision = (int(value) for value in result)
        if _lesson_board_cache_revisions.get(lesson_id) == previous_revision:
            _lesson_board_cache_revisions[lesson_id] = revision
        return revision
    except Exception as exc:
        logger.warning("Fast whiteboard page update failed for lesson %s: %s", lesson_id, exc)
        return _next_board_revision(lesson_id)


_flask_app = None
_socketio_instance = None
_lesson_persist_timers: dict[int, Any] = {}
_lesson_persist_lock = RLock()
_lesson_board_persist_locks: dict[int, RLock] = {}
_lesson_code_persist_timers: dict[int, Any] = {}
_lesson_code_persist_lock = RLock()


@contextmanager
def _lesson_board_persistence_lock(lesson_id: int):
    """Serialize persistence snapshots without blocking live board mutations on SQL I/O."""
    lesson_id = int(lesson_id)
    local_lock = _lesson_board_persist_locks.setdefault(lesson_id, RLock())
    with local_lock:
        from app.runtime_state import get_redis_client, is_single_process_mode

        client = get_redis_client()
        if client is None:
            if not is_single_process_mode():
                raise BoardMutationLockError("Distributed whiteboard persistence lock is unavailable")
            yield
            return

        redis_lock = client.lock(
            f"boostudy:board:{lesson_id}:persist_lock",
            timeout=120,
            blocking_timeout=60,
        )
        try:
            acquired = redis_lock.acquire(blocking=True)
        except Exception as exc:
            if not is_single_process_mode():
                raise BoardMutationLockError("Could not acquire the distributed whiteboard persistence lock") from exc
            logger.exception("Falling back to the local persistence lock for lesson %s", lesson_id)
            yield
            return
        if not acquired:
            raise BoardMutationLockError(f"Timed out acquiring whiteboard persistence lock for lesson {lesson_id}")
        try:
            yield
        finally:
            try:
                redis_lock.release()
            except Exception:
                logger.exception("Could not release whiteboard persistence lock for lesson %s", lesson_id)


def _lock_and_get_lesson(lesson_id: int):
    from app.models import Lesson, db
    query = db.session.query(Lesson).filter(Lesson.lesson_id == lesson_id)
    try:
        bind = db.session.get_bind()
        if bind and bind.dialect.name == "postgresql":
            query = query.with_for_update()
    except Exception:
        pass
    return query.first()


def emit_lesson_code_persisted(lesson_id: int, payload: dict) -> None:
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None) or _socketio_instance
        if sio:
            sio.emit("lesson_code_persisted", payload, room=_room(lesson_id), namespace="/lesson")
    except Exception as e:
        logger.warning("emit_lesson_code_persisted failed: %s", e)


def _schedule_persist_cached_code_state(lesson_id: int, page_id: str | None = None, delay: float = 1.0) -> None:
    from threading import Timer
    timer_key = (lesson_id, str(page_id) if page_id else None)
    with _lesson_code_persist_lock:
        existing = _lesson_code_persist_timers.get(timer_key)
        if existing:
            try:
                existing.cancel()
            except Exception:
                pass
        t = Timer(delay, _persist_cached_code_state, args=[lesson_id, page_id])
        t.daemon = True
        _lesson_code_persist_timers[timer_key] = t
        t.start()


def _load_cached_code_state(lesson_id: int, page_id: str | None = None) -> dict[str, Any] | None:
    from app.runtime_state import get_json, set_json, get_dirty_code
    ckey = _code_state_key(lesson_id, page_id)
    redis_state = get_json(ckey)
    if isinstance(redis_state, dict) and redis_state:
        if isinstance(redis_state.get("files"), dict):
            redis_state["files"] = {str(k): _canonicalize_lf(str(v)) for k, v in redis_state["files"].items()}
        if redis_state.get("code") is not None:
            redis_state["code"] = _canonicalize_lf(str(redis_state["code"]))
        _set_code_state_cache(lesson_id, page_id, redis_state)
        dirty = get_dirty_code(lesson_id)
        if dirty and dirty.get("revision"):
            _schedule_persist_cached_code_state(lesson_id, page_id=page_id, delay=0.5)
        return redis_state

    cached = _get_code_state_cache(lesson_id, page_id)
    if cached:
        return cached

    def _fetch():
        from app.models import Lesson
        lesson = Lesson.query.get(lesson_id)
        if lesson:
            summaries = getattr(lesson, "review_summaries", None) or {}
            page_workspaces = summaries.get("_os_page_workspaces") or {}
            stored = None
            if page_id and page_id in page_workspaces:
                stored = page_workspaces[page_id]
            elif not page_id or str(page_id) == "page_1":
                stored = summaries.get("_os_workspace")
            elif summaries.get("_os_workspace"):
                board_doc = getattr(getattr(lesson, "whiteboard", None), "document_state", None) or {}
                pages = board_doc.get("pages") or []
                if pages and pages[0].get("id") == str(page_id):
                    stored = summaries.get("_os_workspace")

            if not stored:
                stored = {
                    "files": {"main.py": ""},
                    "open_tabs": ["main.py"],
                    "active_file": "main.py",
                    "code": "",
                    "file_name": "main.py",
                    "revision": 1,
                    "version": 1,
                }

            if isinstance(stored, dict) and stored:
                raw_files = stored.get("files")
                files_dict: dict[str, str] = {}
                if isinstance(raw_files, dict) and raw_files:
                    files_dict = {str(k)[:120]: _canonicalize_lf(str(v)[:100000]) for k, v in raw_files.items()}
                elif stored.get("code") is not None:
                    fname = str(stored.get("file_name") or "main.py")[:120]
                    files_dict[fname] = _canonicalize_lf(str(stored.get("code") or "")[:100000])

                if not files_dict:
                    files_dict["main.py"] = ""

                raw_tabs = stored.get("open_tabs")
                open_tabs: list[str] = []
                if isinstance(raw_tabs, list) and raw_tabs:
                    open_tabs = [str(t)[:120] for t in raw_tabs if str(t)[:120] in files_dict]
                if not open_tabs:
                    open_tabs = list(files_dict.keys())[:1]

                active_file = str(stored.get("active_file") or stored.get("file_name") or open_tabs[0])[:120]
                deleted_files = list(stored.get("deleted_files") or [])
                for df in deleted_files:
                    files_dict.pop(df, None)
                    if df in open_tabs:
                        open_tabs.remove(df)
                if not files_dict:
                    files_dict["main.py"] = ""
                if not open_tabs:
                    open_tabs = ["main.py"]
                if active_file not in files_dict:
                    active_file = open_tabs[0]

                rev = int(stored.get("revision") or stored.get("version") or 1)
                state = {
                    "file_name": active_file,
                    "code": files_dict.get(active_file, ""),
                    "files": files_dict,
                    "open_tabs": open_tabs,
                    "active_file": active_file,
                    "deleted_files": deleted_files,
                    "revision": rev,
                    "version": rev,
                    "page_id": str(page_id) if page_id else None,
                    "updated_at": stored.get("updated_at") or int(time() * 1000),
                    "last_modified_by": stored.get("last_modified_by"),
                }
                _set_code_state_cache(lesson_id, page_id, state)
                set_json(ckey, state, ttl_seconds=LESSON_CACHE_TTL)
                return state
        return None

    try:
        from flask import current_app
        if not current_app and _flask_app:
            with _flask_app.app_context():
                return _fetch()
        else:
            return _fetch()
    except Exception as e:
        logger.warning("Error loading cached code state for lesson %s page %s: %s", lesson_id, page_id, e)
    return _get_code_state_cache(lesson_id, page_id)


def _update_cached_code_state(lesson_id: int, state: dict[str, Any], page_id: str | None = None) -> None:
    from app.runtime_state import set_json
    p_id = str(page_id) if page_id else state.get("page_id")
    _set_code_state_cache(lesson_id, p_id, state)
    set_json(_code_state_key(lesson_id, p_id), state, ttl_seconds=LESSON_CACHE_TTL)


def _persist_cached_code_state(lesson_id: int, page_id: str | None = None) -> None:
    timer_key = (lesson_id, str(page_id) if page_id else None)
    with _lesson_code_persist_lock:
        _lesson_code_persist_timers.pop(timer_key, None)
        _lesson_code_persist_timers.pop(lesson_id, None)

    def _do_persist():
        try:
            from app.models import Lesson, db
            from sqlalchemy.orm.attributes import flag_modified
            operation_lock = _lesson_operation_locks.setdefault(lesson_id, RLock())
            with operation_lock:
                state = _get_code_state_cache(lesson_id, page_id)
                if not state:
                    return
                lesson = _lock_and_get_lesson(lesson_id)
                if not lesson:
                    return
                summaries = dict(getattr(lesson, "review_summaries", None) or {})
                active_file = str(state.get("active_file") or state.get("file_name") or "main.py")[:120]
                files_dict = dict(state.get("files") or {})
                if active_file not in files_dict and "code" in state:
                    files_dict[active_file] = state["code"]
                open_tabs = list(state.get("open_tabs") or [active_file])
                revision = int(state.get("revision") or state.get("version") or 1)

                page_workspaces = dict(summaries.get("_os_page_workspaces") or {})
                cur_page_ws = page_workspaces.get(str(page_id)) if page_id else summaries.get("_os_workspace") or {}
                db_rev = int((cur_page_ws or {}).get("revision") or (cur_page_ws or {}).get("version") or 0)
                if db_rev > revision:
                    logger.info("Persist skipped for lesson %s page %s: DB revision %s > cache revision %s", lesson_id, page_id, db_rev, revision)
                    return

                deleted_files = list(state.get("deleted_files") or [])
                workspace_data = {
                    "files": files_dict,
                    "deleted_files": deleted_files,
                    "open_tabs": open_tabs,
                    "active_file": active_file,
                    "code": files_dict.get(active_file, ""),
                    "file_name": active_file,
                    "revision": revision,
                    "version": revision,
                    "page_id": str(page_id) if page_id else None,
                    "updated_at": state.get("updated_at") or int(time() * 1000),
                    "last_modified_by": state.get("last_modified_by"),
                }
                if page_id:
                    page_workspaces[str(page_id)] = workspace_data
                    summaries["_os_page_workspaces"] = page_workspaces
                if not page_id or str(page_id) == "page_1":
                    summaries["_os_workspace"] = workspace_data

                lesson.review_summaries = summaries
                flag_modified(lesson, "review_summaries")
                db.session.commit()
                from app.runtime_state import clear_dirty_code
                clear_dirty_code(lesson_id, expected_revision=revision)
                logger.debug("Persisted code state for lesson %s page %s (rev %s, %s files)", lesson_id, page_id, revision, len(files_dict))

                emit_lesson_code_persisted(lesson_id, {
                    "lesson_id": lesson_id,
                    "page_id": str(page_id) if page_id else "page_1",
                    "file_name": active_file,
                    "revision": revision,
                    "updated_at": workspace_data.get("updated_at"),
                    "status": "saved",
                    "durable": True,
                })
        except Exception as e:
            logger.warning("Error persisting cached code state for lesson %s page %s: %s", lesson_id, page_id, e)

    global _flask_app
    if _flask_app:
        with _flask_app.app_context():
            _do_persist()
    else:
        try:
            from flask import current_app
            if current_app:
                with current_app.app_context():
                    _do_persist()
            else:
                _do_persist()
        except Exception as e:
            logger.warning("Error persisting cached code state outside app context for lesson %s page %s: %s", lesson_id, page_id, e)
        except Exception:
            _do_persist()


def _revalidate_distributed_state(lesson_id: int) -> None:
    """
    Called when Redis connectivity is restored.
    Compares PostgreSQL state with Redis state, reconciles without letting stale state
    overwrite newer state, clears dirty flags conditionally, and broadcasts lesson_sync_restored.
    """
    from app.runtime_state import is_distributed_runtime_healthy, set_json, get_json, clear_dirty_code
    if not is_distributed_runtime_healthy():
        return

    def _do_revalidate():
        from app.models import Lesson
        lesson = Lesson.query.get(lesson_id)
        if not lesson:
            return
        summaries = getattr(lesson, "review_summaries", None) or {}
        stored = summaries.get("_os_workspace") or {}
        db_rev = int(stored.get("revision") or stored.get("version") or 0)

        redis_state = get_json(_code_state_key(lesson_id)) or {}
        redis_rev = int(redis_state.get("revision") or redis_state.get("version") or 0)

        if db_rev >= redis_rev and db_rev > 0:
            # DB is authoritative or newer (e.g. teacher saved while Redis was degraded)
            authoritative_state = stored
            set_json(_code_state_key(lesson_id), authoritative_state, ttl_seconds=LESSON_CACHE_TTL)
            _lesson_code_state[lesson_id] = authoritative_state
            clear_dirty_code(lesson_id, expected_revision=db_rev)
        elif redis_rev > db_rev:
            # Redis is newer: do not clobber newer Redis state with older DB state
            authoritative_state = redis_state
            _lesson_code_state[lesson_id] = authoritative_state
            _schedule_persist_cached_code_state(lesson_id, delay=0.1)
        else:
            authoritative_state = redis_state or stored
            if authoritative_state:
                _lesson_code_state[lesson_id] = authoritative_state

        if authoritative_state:
            try:
                from flask import current_app
                sio = getattr(current_app, "socketio", None) or _socketio_instance
                if sio:
                    sio.emit("lesson_sync_restored", {
                        "lesson_id": lesson_id,
                        "revision": authoritative_state.get("revision", 1),
                        "message": "Распределённая синхронизация восстановлена. Состояние актуализировано.",
                    }, room=_room(lesson_id), namespace="/lesson")
                    sio.emit("lesson_code_snapshot", {"lesson_id": lesson_id, **authoritative_state, "page_id": "page_1"}, room=_room(lesson_id), namespace="/lesson")
            except Exception as e:
                logger.warning("Error emitting lesson_sync_restored: %s", e)

    try:
        from flask import current_app
        if not current_app and _flask_app:
            with _flask_app.app_context():
                _do_revalidate()
        else:
            _do_revalidate()
    except Exception as e:
        logger.warning("Error in _revalidate_distributed_state for lesson %s: %s", lesson_id, e)


def _schedule_persist_cached_board_strokes(
    lesson_id: int,
    delay: float = 1.2,
    *,
    sync_redis: bool = True,
) -> None:
    if sync_redis:
        _sync_cached_board_to_redis(lesson_id)
    from threading import Timer

    def enqueue_persist_if_current() -> None:
        with _lesson_persist_lock:
            if _lesson_persist_timers.get(lesson_id) is not timer:
                return
            _lesson_persist_timers.pop(lesson_id, None)

        try:
            from os import environ

            from celery_app import celery

            broker_url = environ.get("A05_BOARD_PERSIST_BROKER_URL")
            if broker_url:
                celery.conf.broker_url = broker_url
            target_revision = _current_board_revision(lesson_id)
            celery.send_task(
                "app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task",
                args=[lesson_id, target_revision],
            )
        except Exception:
            logger.exception("Could not queue whiteboard persistence for lesson %s", lesson_id)
            _schedule_persist_cached_board_strokes(lesson_id, delay=5.0, sync_redis=False)

    def persist_if_current() -> None:
        from os import environ

        use_celery = (environ.get("A05_BOARD_PERSIST_USE_CELERY") or "").strip().lower() in {
            "1", "true", "yes", "on",
        }
        environment = (environ.get("ENVIRONMENT") or "").strip().lower()
        if use_celery or environment in {"production", "prod", "staging", "sandbox"}:
            enqueue_persist_if_current()
        else:
            _persist_cached_board_strokes(lesson_id, expected_timer=timer)

    with _lesson_persist_lock:
        existing = _lesson_persist_timers.get(lesson_id)
        if existing:
            try:
                existing.cancel()
            except Exception:
                pass
        timer = Timer(delay, persist_if_current)
        timer.daemon = True
        _lesson_persist_timers[lesson_id] = timer
        timer.start()


def flush_all_pending_board_persists() -> list[int]:
    """Cancel all pending debounce timers and flush dirty lessons before process shutdown."""
    flushed: list[int] = []
    with _lesson_persist_lock:
        pending_items = list(_lesson_persist_timers.items())
        _lesson_persist_timers.clear()
    for lesson_id, timer in pending_items:
        try:
            timer.cancel()
        except Exception:
            pass
        try:
            _sync_cached_board_to_redis(lesson_id)
        except Exception as exc:
            logger.warning("Graceful Redis sync failed for lesson %s: %s", lesson_id, exc)
        try:
            from os import environ
            use_celery = (environ.get("A05_BOARD_PERSIST_USE_CELERY") or "").strip().lower() in {
                "1", "true", "yes", "on",
            }
            environment = (environ.get("ENVIRONMENT") or "").strip().lower()
            if use_celery or environment in {"production", "prod", "staging", "sandbox"}:
                from celery_app import celery
                celery.send_task(
                    "app.tasks.whiteboard_persistence.persist_cached_board_snapshot_task",
                    args=[lesson_id, _current_board_revision(lesson_id)],
                )
            else:
                _persist_cached_board_strokes(lesson_id)
            flushed.append(lesson_id)
        except Exception as exc:
            logger.warning("Graceful board persist flush failed for lesson %s: %s", lesson_id, exc)
    return flushed


def _advance_board_revision_to(lesson_id: int, target_revision: int) -> int:
    """Monotonically advance Redis/memory board revision after durable HTTP mutations."""
    target = int(target_revision or 0)
    if target <= 0:
        return _current_board_revision(lesson_id)
    from app.runtime_state import get_redis_client, _state_lock, _memory_store
    rev_key = _board_revision_key(lesson_id)
    client = get_redis_client()
    if client is not None:
        try:
            script = """
                local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
                local tgt = tonumber(ARGV[1])
                if tgt > cur then
                    redis.call('SETEX', KEYS[1], tonumber(ARGV[2]), tostring(tgt))
                    return tgt
                end
                return cur
            """
            res = int(client.eval(script, 1, rev_key, target, int(LESSON_CACHE_TTL)))
            _lesson_board_cache_revisions[lesson_id] = max(_lesson_board_cache_revisions.get(lesson_id, 0), res)
            return res
        except Exception:
            pass
    with _state_lock:
        cur = max(int(_memory_store.get(rev_key) or 0), int(_lesson_board_cache_revisions.get(lesson_id) or 0))
        nxt = max(cur, target)
        _memory_store[rev_key] = nxt
        _lesson_board_cache_revisions[lesson_id] = nxt
        return nxt


def _release_socket_db_session() -> None:
    try:
        from core.db_models import db as _db
        _db.session.remove()
    except Exception:
        pass


import atexit as _atexit
import signal as _signal
import threading as _threading

_atexit.register(flush_all_pending_board_persists)


def _install_sigterm_flush_handler() -> None:
    if _threading.current_thread() is not _threading.main_thread():
        return
    try:
        prev = _signal.getsignal(_signal.SIGTERM)
        if getattr(prev, "_boostudy_flush_wrapped", False):
            return

        def _sigterm_handler(signum, frame):
            try:
                flush_all_pending_board_persists()
            except Exception:
                pass
            if callable(prev):
                prev(signum, frame)
            elif prev == _signal.SIG_DFL:
                _signal.signal(_signal.SIGTERM, _signal.SIG_DFL)
                import os
                os.kill(os.getpid(), _signal.SIGTERM)

        _sigterm_handler._boostudy_flush_wrapped = True  # type: ignore[attr-defined]
        _signal.signal(_signal.SIGTERM, _sigterm_handler)
    except Exception:
        pass


_install_sigterm_flush_handler()


def _persist_cached_board_strokes(
    lesson_id: int,
    expected_timer=None,
    *,
    minimum_revision: int | None = None,
) -> None:
    with _lesson_persist_lock:
        current_timer = _lesson_persist_timers.get(lesson_id)
        if expected_timer is not None and current_timer is not expected_timer:
            return
        _lesson_persist_timers.pop(lesson_id, None)
        if expected_timer is None and current_timer is not None:
            try:
                current_timer.cancel()
            except Exception:
                pass

    def _do_persist():
        from os import environ

        diagnostics_enabled = environ.get("A05_SOCKET_DIAGNOSTICS") == "1"
        persist_started_at = monotonic() if diagnostics_enabled else 0.0
        db = None
        if diagnostics_enabled:
            logger.warning("A05 board_persist stage=started lesson_id=%s", lesson_id)
        try:
            from app.models import Lesson, db, moscow_now
            from app.lessons.lesson_socket import _lock_and_get_lesson
            from sqlalchemy.orm.attributes import flag_modified
            from app.runtime_state import get_redis_client

            with _lesson_board_persistence_lock(lesson_id):
                persistence_lock_acquired_at = monotonic() if diagnostics_enabled else 0.0
                if diagnostics_enabled:
                    logger.warning("A05 board_persist stage=persistence_lock_acquired lesson_id=%s wait_ms=%.1f", lesson_id, (persistence_lock_acquired_at - persist_started_at) * 1000)
                if minimum_revision is not None:
                    persisted_revision = _get_db_board_revision(lesson_id)
                    if persisted_revision >= int(minimum_revision):
                        if diagnostics_enabled:
                            logger.warning(
                                "A05 board_persist stage=already_persisted lesson_id=%s target_revision=%s persisted_revision=%s",
                                lesson_id,
                                minimum_revision,
                                persisted_revision,
                            )
                        return

                with _lesson_board_mutation_lock(lesson_id):
                    mutation_lock_acquired_at = monotonic() if diagnostics_enabled else 0.0
                    if get_redis_client() is not None:
                        _load_cached_board_data(lesson_id)
                    # Board mutations replace stroke/page objects instead of editing them in place,
                    # so shallow snapshots keep the lock window independent of board size.
                    strokes = list(_lesson_board_strokes.get(lesson_id, {}).values())
                    pages = [
                        dict(page)
                        for page in (_lesson_board_pages.get(lesson_id) or [{"id": "page_1", "title": "Страница 1", "background": "dots"}])
                    ]
                    active_page_id = _lesson_board_active_page.get(lesson_id) or "page_1"
                    tombstones = sorted(_lesson_board_tombstones.get(lesson_id, set()))
                    snapshot_revision = int(_lesson_board_cache_revisions.get(lesson_id) or 0)
                mutation_lock_released_at = monotonic() if diagnostics_enabled else 0.0
                if diagnostics_enabled:
                    logger.warning(
                        "A05 board_persist stage=snapshot_captured lesson_id=%s stroke_count=%s revision=%s mutation_lock_hold_ms=%.1f",
                        lesson_id,
                        len(strokes),
                        snapshot_revision,
                        (mutation_lock_released_at - mutation_lock_acquired_at) * 1000,
                    )

                target_lesson = _lock_and_get_lesson(lesson_id)
                if not target_lesson:
                    target_lesson = Lesson.query.get(lesson_id)
                if target_lesson:
                    summaries = dict(getattr(target_lesson, "review_summaries", None) or {})
                    state = dict(summaries.get("_studio") or {})
                    board = dict(state.get("board") or {})
                    rev = max(int(board.get("revision") or 0) + 1, snapshot_revision)

                    state["board"] = {
                        "strokes": strokes,
                        "pages": pages,
                        "active_page_id": active_page_id,
                        "tombstones": tombstones,
                        "revision": rev,
                        "updated_at": moscow_now().isoformat(),
                    }
                    summaries["_studio"] = state
                    target_lesson.review_summaries = summaries
                    flag_modified(target_lesson, "review_summaries")

                    # Keep LessonWhiteboard synchronized in the exact same atomic transaction with PostgreSQL row locking
                    document_conversion_ms = 0.0
                    document_normalization_ms = 0.0
                    try:
                        from app.models import LessonWhiteboard
                        from app.lessons.whiteboard_service import convert_v2_board_to_document, default_document, normalize_document
                        bind = db.session.get_bind()
                        wb_query = db.session.query(LessonWhiteboard).filter(LessonWhiteboard.lesson_id == lesson_id)
                        if bind and bind.dialect.name == "postgresql":
                            wb_query = wb_query.with_for_update()
                        wb = wb_query.first()
                        if wb is None:
                            wb = LessonWhiteboard(
                                lesson_id=lesson_id,
                                miro_board_id=f"local-{lesson_id}",
                                board_name=f"Комната урока #{lesson_id}",
                                provider="boostudy",
                                document_state=default_document(),
                                document_version=0,
                                is_active=True,
                                allow_student_edit=True,
                            )
                            db.session.add(wb)
                        # V2 canvas owns page geometry. The whiteboard document also
                        # owns lesson permissions and presentation state; replacing the
                        # whole document here resets confirmed control.update changes.
                        document_conversion_started_at = monotonic() if diagnostics_enabled else 0.0
                        canvas_document = convert_v2_board_to_document(strokes, pages, active_page_id, include_teacher=True)
                        document_conversion_ms = (monotonic() - document_conversion_started_at) * 1000 if diagnostics_enabled else 0.0
                        document_normalization_started_at = monotonic() if diagnostics_enabled else 0.0
                        existing_document = wb.document_state if isinstance(wb.document_state, dict) else default_document()
                        metadata_document = dict(existing_document)
                        existing_pages = existing_document.get("pages")
                        metadata_document["pages"] = [
                            {key: value for key, value in page.items() if key != "objects"}
                            for page in existing_pages
                            if isinstance(page, dict)
                        ] if isinstance(existing_pages, list) else []
                        # The V2 conversion replaces every page's objects below. Avoid deep-copying
                        # thousands of old objects only to discard them in the same persistence pass.
                        document = normalize_document(metadata_document)
                        document_normalization_ms = (monotonic() - document_normalization_started_at) * 1000 if diagnostics_enabled else 0.0
                        previous_pages = {page.get("id"): page for page in document.get("pages", [])}
                        document["pages"] = [
                            {**previous_pages.get(page["id"], {}), **page}
                            for page in canvas_document["pages"]
                        ]
                        document["active_page_id"] = canvas_document["active_page_id"]
                        presentation = document.get("presentation", {})
                        if presentation.get("page_id") not in {page["id"] for page in document["pages"]}:
                            presentation["page_id"] = document["active_page_id"]
                        wb.document_state = document
                        wb.document_version = max(int(wb.document_version or 0), rev) + 1
                        wb.updated_at = moscow_now()
                    except Exception as wb_err:
                        logger.warning("Error syncing LessonWhiteboard for lesson %s: %s", lesson_id, wb_err)

                    db_commit_started_at = monotonic() if diagnostics_enabled else 0.0
                    db_commit_cpu_started_at = thread_time() if diagnostics_enabled else 0.0
                    db.session.commit()
                    if diagnostics_enabled:
                        logger.warning(
                            "A05 board_persist stage=database_commit lesson_id=%s stroke_count=%s convert_ms=%.1f normalize_ms=%.1f commit_ms=%.1f commit_thread_cpu_ms=%.1f",
                            lesson_id,
                            len(strokes),
                            document_conversion_ms,
                            document_normalization_ms,
                            (monotonic() - db_commit_started_at) * 1000,
                            (thread_time() - db_commit_cpu_started_at) * 1000,
                        )
                    # Keep incremental Redis strokes as an overlay; rewriting the full
                    # board here blocks Redis commands while large snapshots are encoded.
                    if diagnostics_enabled:
                        logger.warning(
                            "A05 board_persist stage=database_committed lesson_id=%s stroke_count=%s mutation_lock_hold_ms=%.1f persistence_lock_hold_ms=%.1f total_ms=%.1f",
                            lesson_id,
                            len(strokes),
                            (mutation_lock_released_at - mutation_lock_acquired_at) * 1000,
                            (monotonic() - persistence_lock_acquired_at) * 1000,
                            (monotonic() - persist_started_at) * 1000,
                        )
        except Exception as e:
            if db is not None:
                try:
                    db.session.rollback()
                except Exception as rollback_error:
                    logger.error(
                        "Failed to roll back board persistence for lesson %s: %s",
                        lesson_id,
                        rollback_error,
                    )
                finally:
                    try:
                        db.session.remove()
                    except Exception as cleanup_error:
                        logger.error(
                            "Failed to remove board persistence session for lesson %s: %s",
                            lesson_id,
                            cleanup_error,
                        )
            logger.warning("Error persisting cached board strokes for lesson %s: %s", lesson_id, e)

    global _flask_app
    if _flask_app:
        with _flask_app.app_context():
            _do_persist()
    else:
        try:
            from flask import current_app
            if current_app:
                with current_app.app_context():
                    _do_persist()
            else:
                _do_persist()
        except Exception:
            _do_persist()





def _room_control(lesson_id: int) -> dict[str, Any]:
    from os import environ

    diagnostics_enabled = environ.get("A05_SOCKET_DIAGNOSTICS") == "1"
    diagnostics_started_at = monotonic() if diagnostics_enabled else 0.0
    cached = _lesson_control_cache.get(lesson_id)
    now = monotonic()
    cache_hit = bool(cached and now - cached[0] < 5.0)
    database_lookup_started_at = monotonic() if diagnostics_enabled else 0.0
    if cache_hit:
        ctrl = dict(cached[1])
    else:
        try:
            from app.lessons.whiteboard_service import get_or_create_board, normalize_control
            from app.models import LessonWhiteboard, db
            db.session.expire_all()
            row = db.session.query(
                LessonWhiteboard.id,
                LessonWhiteboard.document_state["presentation"]["control"],
            ).filter_by(lesson_id=lesson_id).first()
            if row is None:
                board = get_or_create_board(lesson_id)
                document = board.document_state if isinstance(board.document_state, dict) else {}
                presentation = document.get("presentation") if isinstance(document.get("presentation"), dict) else {}
                raw_control = presentation.get("control")
            else:
                raw_control = row[1]
            ctrl = normalize_control(raw_control)
            _lesson_control_cache[lesson_id] = (now, dict(ctrl))
        except Exception:
            ctrl = {}
    database_lookup_ms = (monotonic() - database_lookup_started_at) * 1000 if diagnostics_enabled else 0.0
    room_ui_lookup_started_at = monotonic() if diagnostics_enabled else 0.0
    ctrl = dict(ctrl)
    freeze_state = _get_room_ui_state(lesson_id, "freeze")
    if isinstance(freeze_state, dict) and (freeze_state.get("is_frozen") or freeze_state.get("freeze_student")):
        ctrl["freeze_student"] = True
        ctrl["is_frozen"] = True
    else:
        ctrl["freeze_student"] = False
        ctrl["is_frozen"] = False
    if diagnostics_enabled:
        total_ms = (monotonic() - diagnostics_started_at) * 1000
        room_ui_lookup_ms = (monotonic() - room_ui_lookup_started_at) * 1000
        if total_ms >= 10:
            logger.info(
                "A05 room control lesson=%s cache_hit=%s database_lookup_ms=%.2f room_ui_lookup_ms=%.2f total_ms=%.2f",
                lesson_id,
                cache_hit,
                database_lookup_ms,
                room_ui_lookup_ms,
                total_ms,
            )
    return ctrl


def _teacher_control_enabled(control: dict[str, Any], key: str) -> bool:
    mode = control.get("mode") or "hybrid"
    if mode == "guided":
        return True
    if mode == "free":
        return False
    return bool(control.get(key))


def _resolve_user_presence_info(user) -> dict[str, Any]:
    role = "teacher"
    if user.is_student():
        role = "student"
    elif user.is_parent():
        role = "parent"
    from app.models import UserProfile, Student
    profile = UserProfile.query.filter_by(user_id=user.id).first()
    student = Student.query.filter_by(user_id=user.id).first() if user.is_student() else None
    name = ""
    school_class = None
    if student:
        name = student.name or ""
        school_class = student.school_class
    if not name and profile:
        name = f"{profile.first_name or ''} {profile.last_name or ''}".strip()
    if not name:
        name = user.username or user.email or "Участник"
    return {
        "user_id": user.id,
        "role": role,
        "name": name,
        "school_class": school_class,
    }


def _canonicalize_lf(text: Any) -> str:
    """Enforce canonical LF (\n) line ending contract across all operational boundaries."""
    if not isinstance(text, str):
        return "" if text is None else str(text)
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _utf16_to_py_offset(s: str, utf16_idx: int) -> int:
    b = s.encode("utf-16-le")
    byte_offset = min(len(b), max(0, utf16_idx * 2))
    return len(b[:byte_offset].decode("utf-16-le", errors="ignore"))


def _py_to_utf16_offset(s: str, py_idx: int) -> int:
    sub = s[:max(0, py_idx)]
    return len(sub.encode("utf-16-le")) // 2


def _ot_transform_position(pos: int, op: dict[str, Any], is_tie_breaker: bool = False) -> int:
    s = int(op.get("start") or 0)
    e = int(op.get("end") or s)
    ins_len = len(str(op.get("inserted") or ""))
    del_len = max(0, e - s)
    delta = ins_len - del_len
    if pos < s:
        return pos
    if pos > e:
        return max(0, pos + delta)
    if pos == s:
        return s + ins_len if is_tie_breaker else s
    return s + ins_len


def _ot_transform_op(op_to_transform: dict[str, Any], concurrent_op: dict[str, Any], is_tie_breaker: bool = False) -> dict[str, Any]:
    s1 = int(op_to_transform.get("start") or 0)
    e1 = int(op_to_transform.get("end") if op_to_transform.get("end") is not None else s1)
    ins1 = _canonicalize_lf(str(op_to_transform.get("inserted") or ""))

    s2 = int(concurrent_op.get("start") or 0)
    e2 = int(concurrent_op.get("end") if concurrent_op.get("end") is not None else s2)
    ins2 = _canonicalize_lf(str(concurrent_op.get("inserted") or ""))
    ins2_len = len(ins2)
    del2_len = max(0, e2 - s2)
    delta2 = ins2_len - del2_len

    # Case 1: op1 entirely before op2
    if e1 < s2:
        return {"start": s1, "end": e1, "inserted": ins1}
    if e1 == s2:
        if s1 == e1 and s2 == e2:  # both pure insertions at same pos
            if is_tie_breaker:
                return {"start": s1 + ins2_len, "end": e1 + ins2_len, "inserted": ins1}
            return {"start": s1, "end": e1, "inserted": ins1}
        return {"start": s1, "end": e1, "inserted": ins1}

    # Case 2: op1 entirely after op2
    if s1 > e2:
        return {"start": max(0, s1 + delta2), "end": max(0, e1 + delta2), "inserted": ins1}
    if s1 == e2:
        return {"start": max(0, s1 + delta2), "end": max(0, e1 + delta2), "inserted": ins1}

    # Case 3: Exactly identical range
    if s1 == s2 and e1 == e2:
        if is_tie_breaker:
            return {"start": s1 + ins2_len, "end": s1 + ins2_len, "inserted": ins1}
        return {"start": s1, "end": s1, "inserted": ins1}

    if s1 == s2 and e1 < e2 and not is_tie_breaker:
        return {"start": s1, "end": s1, "inserted": ins1}
    if s1 == s2 and e1 > e2 and not is_tie_breaker:
        return {"start": s1, "end": e1 + delta2, "inserted": ins1 + ins2}

    if s2 < s1 and e1 <= e2:
        return {"start": s2, "end": s2, "inserted": ""}

    # Case 4: op1 is an insertion strictly inside op2's deletion
    if s1 == e1 and s2 < s1 < e2:
        return {"start": s2, "end": s2, "inserted": ""}

    # Case 5: General overlapping ranges
    # Calculate new start
    if s1 < s2:
        new_s = s1
    elif s1 <= e2:
        new_s = s2 + ins2_len
    else:
        new_s = max(0, s1 + delta2)

    # Calculate new end
    if e1 < s2:
        new_e = e1
    elif s1 < s2 and s2 <= e1 < e2:
        new_e = s2
    elif e1 <= e2:
        new_e = s2 + ins2_len
    else:
        new_e = max(0, e1 + delta2)

    return {"start": min(new_s, new_e), "end": max(new_s, new_e), "inserted": ins1}


def is_user_banned_from_lesson(lesson_id: int, user_id: int) -> bool:
    """Check if user has an active ban from this lesson in Redis or DB."""
    try:
        from app.runtime_state import get_redis_client
        client = get_redis_client()
        if client:
            if bool(client.sismember(f"lesson:{lesson_id}:banned_users", str(user_id))):
                return True
    except Exception:
        pass
    try:
        from core.db_models import LessonParticipantBan
        ban = LessonParticipantBan.query.filter_by(
            lesson_id=int(lesson_id),
            user_id=int(user_id),
            is_active=True,
        ).first()
        if ban:
            try:
                from app.runtime_state import get_redis_client
                client = get_redis_client()
                if client:
                    client.sadd(f"lesson:{lesson_id}:banned_users", str(user_id))
            except Exception:
                pass
            return True
    except Exception:
        pass
    return False


def register_lesson_socket(socketio, app=None) -> None:
    global _flask_app, _socketio_instance
    _socketio_instance = socketio
    if app is not None:
        _flask_app = app
    else:
        try:
            from flask import current_app
            _flask_app = getattr(socketio, 'app', None) or (current_app._get_current_object() if current_app else None)
        except Exception:
            _flask_app = getattr(socketio, 'app', None)

    from flask import request
    from flask_login import current_user
    from app.utils.relationship_scope import get_confirmed_student_user_ids_for_parent
    from app.lessons.routes import _whiteboard_access
    from app.lessons.whiteboard_service import WhiteboardOperationError

    def _sync_socket_user() -> None:
        from flask import g, session
        from app.utils.login_session import parse_login_session_user_id
        sess_uid = parse_login_session_user_id(session.get('_user_id'))
        cached = getattr(g, '_login_user', None)
        if cached is not None:
            if sess_uid is None or str(getattr(cached, 'id', None)) != str(sess_uid):
                g.pop('_login_user', None)

    @socketio.on("connect", namespace="/lesson")
    def _on_connect(auth=None):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return False
        return True

    @socketio.on("disconnect", namespace="/lesson")
    def _on_disconnect():
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        uid = current_user.id
        for lid, users in list(_lesson_presence.items()):
            identity = users.get(uid, {})
            is_current_connection = bool(identity and identity.get("sid") == request.sid)
            cursor_prefix = f"{lid}:{uid}:"
            for cursor_key in [key for key in _lesson_code_cursor_emit_at if key.startswith(cursor_prefix)]:
                _lesson_code_cursor_emit_at.pop(cursor_key, None)
            for ping_key in [key for key in _lesson_code_line_ping_emit_at if key.startswith(cursor_prefix)]:
                _lesson_code_line_ping_emit_at.pop(ping_key, None)
            for code_key in [key for key in _lesson_code_update_emit_at if key.startswith(cursor_prefix)]:
                _lesson_code_update_emit_at.pop(code_key, None)
            if is_current_connection:
                socketio.emit(
                    "lesson_code_cursor_clear",
                    {"lesson_id": lid, "user_id": uid},
                    room=_room(lid),
                    namespace="/lesson",
                    include_self=False,
                )
            pointer_prefix = f"{lid}:{uid}:"
            for pointer_key in [key for key in _lesson_pointer_emit_at if key.startswith(pointer_prefix)]:
                _lesson_pointer_emit_at.pop(pointer_key, None)
            for laser_key in [key for key in _lesson_laser_emit_at if key.startswith(pointer_prefix)]:
                _lesson_laser_emit_at.pop(laser_key, None)
            active_strokes = _live_strokes.get(lid, {})
            for stroke_key, stroke in list(active_strokes.items()):
                if not stroke_key.startswith(f"{uid}:") or (stroke.get("sid") and stroke.get("sid") != request.sid):
                    continue
                stroke_id = stroke_key.split(":", 1)[1]
                socketio.emit(
                    "whiteboard_live_stroke",
                    {"lesson_id": lid, "stroke_id": stroke_id, "phase": "cancel", "user_id": uid},
                    room=_room(lid),
                    namespace="/lesson",
                    include_self=False,
                )
                active_strokes.pop(stroke_key, None)
            if not active_strokes:
                _live_strokes.pop(lid, None)
            released_locks = _release_object_locks(lid, uid, sid=request.sid)
            if released_locks:
                socketio.emit(
                    "board_object_unlock",
                    {"lesson_id": lid, "ids": released_locks, "user_id": uid},
                    room=_room(lid),
                    namespace="/lesson",
                    include_self=False,
                )
            if is_current_connection or uid in users:
                presence_list, is_empty = _unregister_user_presence(lid, uid, request.sid)
                _lesson_control_cache.pop(lid, None)
                socketio.emit(
                    "lesson_presence",
                    _presence_payload(lid, presence_list),
                    room=_room(lid),
                    namespace="/lesson",
                )
                if is_empty:
                    _remove_all_room_ui(lid)
                    _persist_cached_code_state(lid)
                    _persist_cached_board_strokes(
                        lid,
                        minimum_revision=_current_board_revision(lid),
                    )
                    _lesson_code_state.pop(lid, None)

    @socketio.on("join_lesson", namespace="/lesson")
    def _on_join_lesson(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        lesson_id = data.get("lesson_id")
        if lesson_id is None:
            return
        try:
            lesson_id = int(lesson_id)
        except Exception:
            return
        lesson, role = _get_lesson_auth(lesson_id)
        if not lesson or not role:
            return
        room = _room(lesson_id)
        from flask_socketio import join_room, leave_room
        # One browser connection represents one active lesson room. Leaving an old
        # room prevents presence and transient events leaking after navigation.
        for previous_lesson_id, users in list(_lesson_presence.items()):
            if previous_lesson_id == lesson_id or current_user.id not in users:
                continue
            leave_room(_room(previous_lesson_id))
            leave_room(_teacher_room(previous_lesson_id))
            leave_room(_student_room(previous_lesson_id))
            previous_strokes = _live_strokes.get(previous_lesson_id, {})
            for stroke_key in [key for key in previous_strokes if key.startswith(f"{current_user.id}:")]:
                previous_strokes.pop(stroke_key, None)
            if not previous_strokes:
                _live_strokes.pop(previous_lesson_id, None)
            presence_list, _ = _unregister_user_presence(previous_lesson_id, current_user.id, request.sid)
            _lesson_control_cache.pop(previous_lesson_id, None)
            socketio.emit(
                "lesson_presence",
                _presence_payload(previous_lesson_id, presence_list),
                room=_room(previous_lesson_id),
                namespace="/lesson",
            )
        join_room(room)
        join_room(f"lesson_{lesson_id}_user_{current_user.id}")
        if role == "teacher":
            join_room(_teacher_room(lesson_id))
        else:
            join_room(_student_room(lesson_id))
        if current_user.is_student() and getattr(lesson, 'student', None):
            if not getattr(lesson, 'student_late', False):
                try:
                    from app.utils.achievement_service import grant_achievement
                    grant_achievement(lesson.student, 'lesson_on_time', commit=True)
                except Exception:
                    pass
        uinfo = _resolve_user_presence_info(current_user)
        presence_info = {
            "user_id": current_user.id,
            "sid": request.sid,
            "tab": "theory",
            "role": role,
            "name": uinfo["name"],
            "school_class": uinfo["school_class"],
            "color": _pointer_colors[int(current_user.id) % len(_pointer_colors)],
            "client_id": None,
            "page_id": None,
            "follow": False,
        }
        # Зарегистрировать в распределённом хранилище и локальной памяти
        presence_list = _register_user_presence(lesson_id, current_user.id, request.sid, presence_info)
        # Отправить текущему клиенту список присутствующих и их вкладки
        socketio.emit("lesson_presence", _presence_payload(lesson_id, presence_list), room=request.sid, namespace="/lesson")
        # Остальным в комнате — обновлённый список (включая нового участника)
        socketio.emit(
            "lesson_presence",
            _presence_payload(lesson_id, presence_list),
            room=room,
            namespace="/lesson",
            include_self=False,
        )
        try:
            from app.lessons.routes import _lesson_studio_state, _lesson_studio_state_for_viewer
            socketio.emit(
                "lesson_studio_updated",
                {
                    "lesson_id": lesson_id,
                    "state": _lesson_studio_state_for_viewer(_lesson_studio_state(lesson), is_teacher=role == "teacher"),
                    "status": lesson.status,
                },
                room=request.sid,
                namespace="/lesson",
            )
        except Exception:
            logger.warning('lesson studio replay failed on join for lesson %s', lesson_id, exc_info=True)
        # Воспроизвести текущее состояние интерфейса комнаты (окна, режимы)
        room_ui_list = _get_all_room_ui(lesson_id)
        for ui_payload in room_ui_list:
            if role != "teacher" and isinstance(ui_payload, dict):
                win_id = ui_payload.get("window_id")
                if win_id in {"teacher-task-bank-window", "teacher-notes-window", "lesson-info-window"}:
                    continue
            socketio.emit("lesson_room_ui_state", ui_payload, room=request.sid, namespace="/lesson")
        # V2 room clients request the authoritative whiteboard snapshot separately
        # via whiteboard_join; avoid serializing and sending the same large board
        # twice on the shared Socket.IO connection.
        skip_board_snapshot = isinstance(data, dict) and data.get("skip_board_snapshot") is True
        if not skip_board_snapshot:
            board_strokes = list(_load_cached_board_strokes(lesson_id).values())
            if role != "teacher":
                board_strokes = [s for s in board_strokes if isinstance(s, dict) and s.get("layer") != "teacher"]
            board_pages = _load_cached_board_pages(lesson_id)
            active_page_id = _load_cached_board_active_page(lesson_id)
            socketio.emit(
                "board_snapshot",
                {
                    "lesson_id": lesson_id,
                    "strokes": board_strokes,
                    "pages": board_pages,
                    "active_page_id": active_page_id,
                },
                room=request.sid,
                namespace="/lesson",
            )
        # Воспроизвести текущую позицию камеры доски только не-преподавателям
        camera_state = _lesson_camera_state.get(lesson_id)
        if camera_state and role != "teacher":
            socketio.emit("whiteboard_live_camera", camera_state, room=request.sid, namespace="/lesson")

    @socketio.on("tab_changed", namespace="/lesson")
    def _on_tab_changed(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        lesson_id = data.get("lesson_id")
        tab = (data.get("tab") or "theory").strip() or "theory"
        if lesson_id is None:
            return
        try:
            lesson_id = int(lesson_id)
        except (TypeError, ValueError):
            return
        uinfo = _resolve_user_presence_info(current_user)
        previous = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
        new_presence = {
            **previous,
            "user_id": current_user.id,
            "sid": request.sid,
            "tab": tab,
            "role": previous.get("role") or uinfo["role"],
            "name": uinfo["name"],
            "school_class": uinfo["school_class"],
            "color": previous.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)],
        }
        presence_list = _register_user_presence(lesson_id, current_user.id, request.sid, new_presence)
        socketio.emit(
            "lesson_presence",
            _presence_payload(lesson_id, presence_list),
            room=_room(lesson_id),
            namespace="/lesson",
        )

    def _apply_single_board_stroke(
        lesson_id: int,
        role: str,
        stroke: dict[str, Any],
        client_stroke_id: Any = None,
        op_id: str | None = None,
        sid: str | None = None,
        emit_broadcast: bool = True,
    ) -> dict[str, Any] | None:
        from os import environ

        diagnostics_enabled = environ.get("A05_SOCKET_DIAGNOSTICS") == "1"
        diagnostic_started_at = monotonic() if diagnostics_enabled else 0.0
        stroke_layer = stroke.get("layer")
        if role != "teacher":
            if stroke_layer == "teacher":
                stroke["layer"] = "student"
                stroke_layer = "student"

        stroke_id = str(stroke.get("id") or "")
        op_id_clean = str(op_id or "")[:120]
        if op_id_clean:
            seen_rev = _lookup_board_op_id(lesson_id, op_id_clean)
            if seen_rev is not None:
                ack_payload = {
                    "lesson_id": lesson_id,
                    "stroke_id": stroke_id,
                    "client_stroke_id": client_stroke_id,
                    "op_id": op_id_clean,
                    "revision": seen_rev,
                    "page_id": str(stroke.get("page_id") or "page_1"),
                    "board_order_index": _board_order_index(stroke),
                    "status": "duplicate",
                }
                if emit_broadcast and sid:
                    socketio.emit("board_ack", ack_payload, room=sid, namespace="/lesson")
                return ack_payload

        if stroke_id:
            try:
                with _live_stroke_serializer(lesson_id, stroke_id), _lesson_board_mutation_lock(lesson_id):
                    mutation_lock_acquired_at = monotonic() if diagnostics_enabled else 0.0
                    if diagnostics_enabled:
                        logger.warning("A05 board_stroke stage=mutation_lock_acquired stroke_id=%s lesson_id=%s elapsed_ms=%.1f", stroke_id, lesson_id, (monotonic() - diagnostic_started_at) * 1000)
                    if _is_stroke_tombstoned(lesson_id, stroke_id):
                        if diagnostics_enabled:
                            logger.warning("A05 board_stroke stage=tombstoned stroke_id=%s lesson_id=%s", stroke_id, lesson_id)
                        return None  # Dropped! Late or replayed packet cannot resurrect deleted object.

                    if not stroke.get("page_id"):
                        stroke["page_id"] = "page_1"
                    if not stroke.get("userId") and not stroke.get("user_id"):
                        stroke["userId"] = current_user.id
                    cache_load_started_at = monotonic() if diagnostics_enabled else 0.0
                    cached = _load_cached_board_strokes(lesson_id)
                    if diagnostics_enabled:
                        logger.warning("A05 board_stroke stage=cache_loaded stroke_id=%s lesson_id=%s cached_stroke_count=%s load_ms=%.1f lock_hold_ms=%.1f", stroke_id, lesson_id, len(cached), (monotonic() - cache_load_started_at) * 1000, (monotonic() - mutation_lock_acquired_at) * 1000)
                    existing = cached.get(stroke_id)
                    if not isinstance(existing, dict):
                        existing = None
                    if existing and role != "teacher" and existing.get("layer") == "teacher":
                        return None

                    candidate = {
                        **(existing or {}),
                        **stroke,
                        "src": stroke.get("src") or (existing or {}).get("src"),
                    }
                    target_page_id = str(candidate.get("page_id") or "page_1")
                    existing_page_id = str(existing.get("page_id") or "page_1") if existing else None
                    if existing and existing_page_id == target_page_id:
                        order_index = _board_order_index(existing)
                        if order_index is None:
                            order_index = _board_stroke_order_index(cached, stroke_id, target_page_id)
                    else:
                        order_index = _next_board_stroke_order_index(
                            cached, target_page_id, exclude_id=stroke_id if existing else None,
                        )
                    candidate["board_order_index"] = order_index
                    if existing and _board_stroke_payload_equal(existing, candidate):
                        # Retries for an already-applied commit only need a fresh ACK.
                        stroke = dict(existing)
                        server_rev = int(existing.get("revision") or _current_board_revision(lesson_id))
                        if op_id_clean:
                            _remember_board_op_id(lesson_id, op_id_clean, server_rev)
                        if diagnostics_enabled:
                            logger.warning("A05 board_stroke stage=duplicate_acked stroke_id=%s lesson_id=%s revision=%s", stroke_id, lesson_id, server_rev)
                    else:
                        cached[stroke_id] = candidate
                        revision_started_at = monotonic() if diagnostics_enabled else 0.0
                        server_rev = _commit_board_stroke_to_redis(lesson_id, stroke_id, candidate)
                        cached[stroke_id]["revision"] = server_rev
                        stroke = cached[stroke_id]
                        if op_id_clean:
                            _remember_board_op_id(lesson_id, op_id_clean, server_rev)
                        _record_board_op(
                            lesson_id,
                            server_rev,
                            "add",
                            {"stroke": stroke, "layer": stroke.get("layer") or "student", "user_id": current_user.id},
                        )
                        if diagnostics_enabled:
                            logger.warning("A05 board_stroke stage=incremental_commit stroke_id=%s lesson_id=%s duration_ms=%.1f", stroke_id, lesson_id, (monotonic() - revision_started_at) * 1000)
                        persist_schedule_started_at = monotonic() if diagnostics_enabled else 0.0
                        _schedule_persist_cached_board_strokes(lesson_id, sync_redis=False)
                        if diagnostics_enabled:
                            logger.warning("A05 board_stroke stage=persist_scheduled stroke_id=%s lesson_id=%s duration_ms=%.1f lock_hold_ms=%.1f", stroke_id, lesson_id, (monotonic() - persist_schedule_started_at) * 1000, (monotonic() - mutation_lock_acquired_at) * 1000)
            except BoardMutationLockError:
                logger.warning("Whiteboard stroke rejected because its mutation lock was unavailable for lesson %s", lesson_id)
                if sid:
                    socketio.emit(
                        "whiteboard_error",
                        {"message": "Синхронизация доски временно недоступна. Повторите действие."},
                        room=sid,
                        namespace="/lesson",
                    )
                return None
        else:
            server_rev = _next_board_revision(lesson_id)

        target_room = _teacher_room(lesson_id) if stroke_layer == "teacher" else _room(lesson_id)
        if diagnostics_enabled:
            logger.warning("A05 board_stroke stage=emit stroke_id=%s lesson_id=%s role=%s revision=%s elapsed_ms=%.1f", stroke_id, lesson_id, role, server_rev, (monotonic() - diagnostic_started_at) * 1000)
        if emit_broadcast:
            socketio.emit(
                "board_stroke",
                {
                    "lesson_id": lesson_id,
                    "stroke": stroke,
                    "user_id": current_user.id,
                    "client_stroke_id": client_stroke_id,
                    "server_revision": server_rev,
                },
                room=target_room,
                namespace="/lesson",
                include_self=False,
            )
        ack_payload = {
            "lesson_id": lesson_id,
            "stroke_id": stroke_id,
            "client_stroke_id": client_stroke_id,
            "op_id": op_id_clean or None,
            "revision": server_rev,
            "page_id": str(stroke.get("page_id") or "page_1"),
            "board_order_index": _board_order_index(stroke),
            "status": "synced",
        }
        if emit_broadcast and sid:
            socketio.emit("board_ack", ack_payload, room=sid, namespace="/lesson")
        return ack_payload

    @socketio.on("board_stroke", namespace="/lesson")
    def _on_board_stroke(data):
        from os import environ

        try:
            diagnostics_enabled = environ.get("A05_SOCKET_DIAGNOSTICS") == "1"
            diagnostic_started_at = monotonic() if diagnostics_enabled else 0.0
            raw_stroke = (data or {}).get("stroke")
            diagnostic_stroke_id = str(raw_stroke.get("id") or "") if isinstance(raw_stroke, dict) else ""
            if diagnostics_enabled:
                logger.warning("A05 board_stroke stage=received stroke_id=%s sid=%s", diagnostic_stroke_id, request.sid)
            _sync_socket_user()
            if not current_user.is_authenticated:
                if diagnostics_enabled:
                    logger.warning("A05 board_stroke stage=unauthenticated stroke_id=%s elapsed_ms=%.1f", diagnostic_stroke_id, (monotonic() - diagnostic_started_at) * 1000)
                return
            lesson_id = (data or {}).get("lesson_id")
            stroke = (data or {}).get("stroke")
            if not lesson_id or not stroke or not isinstance(stroke, dict):
                return
            try:
                lesson_id = int(lesson_id)
            except (TypeError, ValueError):
                return
            lesson, role = _get_lesson_auth(lesson_id)
            if not lesson or not role or role == "parent":
                if diagnostics_enabled:
                    logger.warning("A05 board_stroke stage=unauthorized stroke_id=%s lesson_id=%s role=%s elapsed_ms=%.1f", diagnostic_stroke_id, lesson_id, role, (monotonic() - diagnostic_started_at) * 1000)
                return

            if role != "teacher":
                from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode
                if not is_distributed_runtime_healthy() and not is_single_process_mode():
                    socketio.emit("whiteboard_error", {
                        "message": "Синхронизация доски временно недоступна. Рисование ограничено во избежание split-brain."
                    }, room=request.sid, namespace="/lesson")
                    return
                control = _room_control(lesson_id)
                if control.get("freeze_student") or control.get("board_locked") or control.get("student_editing") is False:
                    socketio.emit("whiteboard_error", {"message": "Рисование заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                    return

            _apply_single_board_stroke(
                lesson_id=lesson_id,
                role=role,
                stroke=stroke,
                client_stroke_id=(data or {}).get("client_stroke_id"),
                op_id=(data or {}).get("op_id"),
                sid=request.sid,
                emit_broadcast=True,
            )
        finally:
            _release_socket_db_session()

    @socketio.on("board_strokes_batch", namespace="/lesson")
    def _on_board_strokes_batch(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        payload = data or {}
        raw_items = payload.get("items") or payload.get("strokes") or []
        if not isinstance(raw_items, list) or not raw_items:
            return
        try:
            lesson_id = int(payload.get("lesson_id"))
        except (TypeError, ValueError):
            return
        lesson, role = _get_lesson_auth(lesson_id)
        if not lesson or not role or role == "parent":
            return
        if role != "teacher":
            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode
            if not is_distributed_runtime_healthy() and not is_single_process_mode():
                socketio.emit("whiteboard_error", {
                    "message": "Синхронизация доски временно недоступна. Рисование ограничено во избежание split-brain."
                }, room=request.sid, namespace="/lesson")
                return
            control = _room_control(lesson_id)
            if control.get("freeze_student") or control.get("board_locked") or control.get("student_editing") is False:
                socketio.emit("whiteboard_error", {"message": "Рисование заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                return
        for item in raw_items[:20]:
            if not isinstance(item, dict):
                continue
            stroke = item.get("stroke") if isinstance(item.get("stroke"), dict) else item
            if not isinstance(stroke, dict) or not stroke.get("id"):
                continue
            _apply_single_board_stroke(
                lesson_id=lesson_id,
                role=role,
                stroke=stroke,
                client_stroke_id=item.get("client_stroke_id"),
                op_id=item.get("op_id"),
                sid=request.sid,
                emit_broadcast=True,
            )

    @socketio.on("board_action", namespace="/lesson")
    def _on_board_action(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        lesson_id = (data or {}).get("lesson_id")
        action = (data or {}).get("action")
        if not lesson_id or not action:
            return
        try:
            lesson_id = int(lesson_id)
        except (TypeError, ValueError):
            return
        lesson, role = _get_lesson_auth(lesson_id)
        if not lesson or not role or role == "parent":
            return

        if role != "teacher":
            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode
            if not is_distributed_runtime_healthy() and not is_single_process_mode():
                socketio.emit("whiteboard_error", {
                    "message": "Синхронизация доски временно недоступна. Действия с доской ограничены во избежание split-brain."
                }, room=request.sid, namespace="/lesson")
                return
            control = _room_control(lesson_id)
            if control.get("freeze_student") or control.get("board_locked") or control.get("student_editing") is False:
                socketio.emit("whiteboard_error", {"message": "Действия с доской заблокированы преподавателем"}, room=request.sid, namespace="/lesson")
                return
        if action == "page_switch":
            sw_page_id = str(data.get("page_id") or "")
            if sw_page_id:
                # Page navigation is view state; do not queue it behind a full board mutation.
                _lesson_board_active_page[lesson_id] = sw_page_id
            server_rev = _set_board_active_page_fast(lesson_id, sw_page_id) if sw_page_id else _next_board_revision(lesson_id)
            if sw_page_id:
                _record_board_op(lesson_id, server_rev, "page_switch", {"action": "page_switch", "page_id": sw_page_id, "layer": "student"})
            socketio.emit(
                "board_action",
                {
                    "lesson_id": lesson_id,
                    "action": action,
                    "page_id": sw_page_id,
                    "server_revision": server_rev,
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
            socketio.emit(
                "board_ack",
                {
                    "lesson_id": lesson_id,
                    "action": action,
                    "revision": server_rev,
                    "status": "synced",
                },
                room=request.sid,
                namespace="/lesson",
            )
            if sw_page_id:
                _schedule_persist_cached_board_strokes(lesson_id, sync_redis=False)
            return

        board_strokes = None if action == "update" else _load_cached_board_strokes(lesson_id)
        if action == "reorder":
            page_id = str(data.get("page_id") or "page_1")
            raw_order = data.get("stroke_ids")
            raw_selected = data.get("selected_stroke_ids")
            page_items = [
                (stroke_id, stroke)
                for stroke_id, stroke in board_strokes.items()
                if isinstance(stroke, dict) and str(stroke.get("page_id") or "page_1") == page_id
            ]
            page_order = [stroke_id for stroke_id, _stroke in page_items]
            public_items = [(stroke_id, stroke) for stroke_id, stroke in page_items if stroke.get("layer") != "teacher"]
            visible_order = page_order if role == "teacher" else [stroke_id for stroke_id, _stroke in public_items]

            def restore_actor_order() -> None:
                actor_order = page_order if role == "teacher" else [stroke_id for stroke_id, _stroke in public_items]
                socketio.emit(
                    "board_action",
                    {"lesson_id": lesson_id, "action": "reorder", "page_id": page_id, "stroke_ids": actor_order},
                    room=request.sid,
                    namespace="/lesson",
                )

            if not isinstance(raw_order, list) or not isinstance(raw_selected, list) or not page_items:
                restore_actor_order()
                socketio.emit(
                    "whiteboard_error",
                    {"message": "Порядок объектов не изменён: доска обновилась, повторите действие."},
                    room=request.sid,
                    namespace="/lesson",
                )
                return

            requested_order = [str(stroke_id or "") for stroke_id in raw_order]
            selected_ids = {str(stroke_id or "") for stroke_id in raw_selected}
            if (
                len(requested_order) != len(visible_order)
                or len(set(requested_order)) != len(requested_order)
                or set(requested_order) != set(visible_order)
                or not selected_ids
                or not selected_ids.issubset(set(visible_order))
            ):
                restore_actor_order()
                socketio.emit(
                    "whiteboard_error",
                    {"message": "Порядок объектов не изменён: доска обновилась, повторите действие."},
                    room=request.sid,
                    namespace="/lesson",
                )
                return

            if role != "teacher":
                selected_strokes = {stroke_id: board_strokes.get(stroke_id) for stroke_id in selected_ids}
                selected_is_owned = all(
                    isinstance(stroke, dict)
                    and stroke.get("layer") != "teacher"
                    and str(stroke.get("userId") or stroke.get("user_id") or "") == str(current_user.id)
                    for stroke in selected_strokes.values()
                )
                before_unselected = [stroke_id for stroke_id in visible_order if stroke_id not in selected_ids]
                after_unselected = [stroke_id for stroke_id in requested_order if stroke_id not in selected_ids]
                if not selected_is_owned or before_unselected != after_unselected:
                    restore_actor_order()
                    socketio.emit(
                        "whiteboard_error",
                        {"message": "Можно менять порядок только своих объектов."},
                        room=request.sid,
                        namespace="/lesson",
                    )
                    return

            if role == "teacher":
                next_page_order = requested_order
            else:
                requested_public = iter(requested_order)
                next_page_order = [
                    next(requested_public) if stroke.get("layer") != "teacher" else stroke_id
                    for stroke_id, stroke in page_items
                ]
            if next_page_order != page_order:
                page_positions = [
                    index for index, (_stroke_id, stroke) in enumerate(board_strokes.items())
                    if isinstance(stroke, dict) and str(stroke.get("page_id") or "page_1") == page_id
                ]
                ordered_entries = iter((stroke_id, board_strokes[stroke_id]) for stroke_id in next_page_order)
                board_entries = list(board_strokes.items())
                for position in page_positions:
                    board_entries[position] = next(ordered_entries)
                board_strokes.clear()
                board_strokes.update(board_entries)
                for order_index, stroke_id in enumerate(next_page_order):
                    board_strokes[stroke_id]["board_order_index"] = order_index
                server_rev = _next_board_revision(lesson_id)
                _schedule_persist_cached_board_strokes(lesson_id)
                next_public_order = [
                    stroke_id for stroke_id in next_page_order
                    if isinstance(board_strokes.get(stroke_id), dict)
                    and board_strokes[stroke_id].get("layer") != "teacher"
                ]
                _record_board_op(
                    lesson_id,
                    server_rev,
                    "reorder",
                    {"action": "reorder", "page_id": page_id, "stroke_ids": next_public_order, "layer": "student"},
                )
                socketio.emit(
                    "board_action",
                    {
                        "lesson_id": lesson_id,
                        "action": "reorder",
                        "page_id": page_id,
                        "stroke_ids": next_page_order,
                        "server_revision": server_rev,
                    },
                    room=_teacher_room(lesson_id),
                    namespace="/lesson",
                    include_self=False,
                )
                socketio.emit(
                    "board_action",
                    {
                        "lesson_id": lesson_id,
                        "action": "reorder",
                        "page_id": page_id,
                        "stroke_ids": next_public_order,
                        "server_revision": server_rev,
                    },
                    room=_student_room(lesson_id),
                    namespace="/lesson",
                    include_self=False,
                )
            else:
                server_rev = _current_board_revision(lesson_id)
            socketio.emit(
                "board_ack",
                {"lesson_id": lesson_id, "action": "reorder", "revision": server_rev, "status": "synced"},
                room=request.sid,
                namespace="/lesson",
            )
            return

        if action == "update":
            raw_strokes = data.get("strokes") or []
            if not isinstance(raw_strokes, list):
                return
            op_id_clean = str(data.get("op_id") or "")[:120]
            drag_id_clean = str(data.get("drag_id") or "")[:96]
            if op_id_clean:
                seen_rev = _lookup_board_op_id(lesson_id, op_id_clean)
                if seen_rev is not None:
                    socketio.emit(
                        "board_ack",
                        {
                            "lesson_id": lesson_id,
                            "action": "update",
                            "op_id": op_id_clean,
                            "revision": seen_rev,
                            "status": "duplicate",
                        },
                        room=request.sid,
                        namespace="/lesson",
                    )
                    return
            raw_client_id = data.get("client_instance_id")
            client_id = str(raw_client_id or "") if isinstance(raw_client_id, str) else ""
            if not client_id or len(client_id) > 80 or not all(char.isalnum() or char in "._-" for char in client_id):
                client_id = ""
            raw_sequence = data.get("client_sequence")
            client_sequence = None
            if isinstance(raw_sequence, int) and not isinstance(raw_sequence, bool):
                if 1 <= raw_sequence <= 9_007_199_254_740_991:
                    client_sequence = raw_sequence
            elif isinstance(raw_sequence, str) and raw_sequence.isdecimal():
                parsed_sequence = int(raw_sequence)
                if 1 <= parsed_sequence <= 9_007_199_254_740_991:
                    client_sequence = parsed_sequence
            if not client_id or client_sequence is None:
                client_id = ""
                client_sequence = None

            try:
                with _lesson_board_mutation_lock(lesson_id):
                    board_strokes = _load_cached_board_strokes(lesson_id)
                    student_updates = []
                    teacher_updates = []
                    superseded_ids = []
                    locked_denied = []
                    updated_versions: dict[str, int] = {}
                    updated_ids: list[str] = []
                    for s in raw_strokes:
                        if not isinstance(s, dict):
                            continue
                        sid = str(s.get("id") or "")
                        if not sid or _is_stroke_tombstoned(lesson_id, sid):
                            continue
                        lock_owner = _object_lock_owner(lesson_id, sid)
                        if lock_owner and int(lock_owner.get("user_id") or 0) != int(current_user.id):
                            locked_denied.append({
                                "id": sid,
                                "user_id": lock_owner.get("user_id"),
                                "name": lock_owner.get("name") or "Участник",
                            })
                            continue
                        cached_s = board_strokes.get(sid)
                        if role != "teacher":
                            if cached_s and cached_s.get("layer") == "teacher":
                                continue
                            if s.get("layer") == "teacher":
                                s["layer"] = "student"
                            if cached_s:
                                owner = str(cached_s.get("userId") or cached_s.get("user_id") or "")
                                if owner and owner != str(current_user.id):
                                    continue
                        if client_id and client_sequence is not None:
                            sequence_field = _board_update_sequence_field(current_user.id, client_id, sid)
                            last_sequence = _get_board_update_sequence(lesson_id, sequence_field)
                            if client_sequence <= last_sequence:
                                superseded_ids.append(sid)
                                continue
                            _set_board_update_sequence(lesson_id, sequence_field, client_sequence)
                        if cached_s:
                            if not s.get("src") and cached_s.get("src"):
                                s["src"] = cached_s["src"]
                            if not s.get("page_id") and cached_s.get("page_id"):
                                s["page_id"] = cached_s["page_id"]
                        prev_ver = int((cached_s or {}).get("obj_version") or 0)
                        next_ver = prev_ver + 1
                        s["obj_version"] = next_ver
                        updated_versions[sid] = next_ver
                        updated_ids.append(sid)
                        target_page_id = str(s.get("page_id") or "page_1")
                        cached_page_id = str(cached_s.get("page_id") or "page_1") if cached_s else None
                        if cached_s and cached_page_id == target_page_id:
                            order_index = _board_order_index(cached_s)
                            if order_index is None:
                                order_index = _board_stroke_order_index(board_strokes, sid, target_page_id)
                        else:
                            order_index = _next_board_stroke_order_index(
                                board_strokes, target_page_id, exclude_id=sid if cached_s else None,
                            )
                        s["board_order_index"] = order_index
                        if not s.get("page_id"):
                            s["page_id"] = "page_1"
                        board_strokes[sid] = s
                        if s.get("layer") == "teacher":
                            teacher_updates.append(s)
                        else:
                            student_updates.append(s)
                    if locked_denied:
                        socketio.emit(
                            "board_object_lock_denied",
                            {
                                "lesson_id": lesson_id,
                                "drag_id": drag_id_clean or None,
                                "denied": locked_denied,
                            },
                            room=request.sid,
                            namespace="/lesson",
                        )
                    if not student_updates and not teacher_updates:
                        if superseded_ids:
                            socketio.emit(
                                "board_ack",
                                {
                                    "lesson_id": lesson_id,
                                    "action": "update",
                                    "stroke_ids": superseded_ids,
                                    "client_sequence": client_sequence,
                                    "op_id": op_id_clean or None,
                                    "revision": _current_board_revision(lesson_id),
                                    "status": "superseded",
                                },
                                room=request.sid,
                                namespace="/lesson",
                            )
                        return
                    server_rev = _next_board_revision(lesson_id)
                    if op_id_clean:
                        _remember_board_op_id(lesson_id, op_id_clean, server_rev)
                    _schedule_persist_cached_board_strokes(lesson_id)
                    released_locks = _release_object_locks(
                        lesson_id,
                        current_user.id,
                        object_ids=updated_ids,
                        drag_id=drag_id_clean or None,
                    )
                    if released_locks:
                        socketio.emit(
                            "board_object_unlock",
                            {
                                "lesson_id": lesson_id,
                                "ids": released_locks,
                                "user_id": current_user.id,
                                "drag_id": drag_id_clean or None,
                            },
                            room=_room(lesson_id),
                            namespace="/lesson",
                            include_self=False,
                        )
                    if student_updates:
                        _record_board_op(
                            lesson_id,
                            server_rev,
                            "update",
                            {"action": "update", "strokes": student_updates, "layer": "student"},
                        )
                        socketio.emit(
                            "board_action",
                            {
                                "lesson_id": lesson_id,
                                "action": "update",
                                "strokes": student_updates,
                                "server_revision": server_rev,
                                "versions": {k: v for k, v in updated_versions.items() if any(u.get("id") == k for u in student_updates)},
                            },
                            room=_room(lesson_id),
                            namespace="/lesson",
                            include_self=False,
                        )
                    if teacher_updates:
                        _record_board_op(
                            lesson_id,
                            server_rev,
                            "update",
                            {"action": "update", "strokes": teacher_updates, "layer": "teacher"},
                        )
                        socketio.emit(
                            "board_action",
                            {
                                "lesson_id": lesson_id,
                                "action": "update",
                                "strokes": teacher_updates,
                                "server_revision": server_rev,
                                "versions": {k: v for k, v in updated_versions.items() if any(u.get("id") == k for u in teacher_updates)},
                            },
                            room=_teacher_room(lesson_id),
                            namespace="/lesson",
                            include_self=False,
                        )
                    socketio.emit(
                        "board_ack",
                        {
                            "lesson_id": lesson_id,
                            "action": "update",
                            "stroke_ids": updated_ids,
                            "superseded_ids": superseded_ids,
                            "client_sequence": client_sequence,
                            "op_id": op_id_clean or None,
                            "revision": server_rev,
                            "versions": updated_versions,
                            "status": "synced",
                        },
                        room=request.sid,
                        namespace="/lesson",
                    )
            except BoardMutationLockError:
                socketio.emit(
                    "whiteboard_error",
                    {"message": "Обновление доски временно недоступно. Повторите действие."},
                    room=request.sid,
                    namespace="/lesson",
                )
            return
        elif action == "delete":
            raw_del_ids = data.get("strokes") or data.get("stroke_ids") or []
            if not isinstance(raw_del_ids, list):
                return
            del_ids = []
            deleted_teacher_layers = 0
            for sid in raw_del_ids:
                s_id_str = str(sid)
                cached_s = board_strokes.get(s_id_str)
                if role != "teacher":
                    if not cached_s:
                        continue
                    if cached_s.get("layer") == "teacher":
                        continue
                    owner = str(cached_s.get("userId") or cached_s.get("user_id") or "")
                    if owner and owner != str(current_user.id):
                        continue
                if cached_s and cached_s.get("layer") == "teacher":
                    deleted_teacher_layers += 1
                del_ids.append(s_id_str)
            if not del_ids:
                return
            for sid in del_ids:
                board_strokes.pop(sid, None)
            _record_stroke_tombstones(lesson_id, del_ids)
            server_rev = _next_board_revision(lesson_id)
            _record_board_op(
                lesson_id,
                server_rev,
                "delete",
                {
                    "action": "delete",
                    "stroke_ids": del_ids,
                    "layer": "teacher" if (deleted_teacher_layers == len(del_ids) and deleted_teacher_layers > 0) else "student",
                },
            )
            _schedule_persist_cached_board_strokes(lesson_id)
            target_room = _teacher_room(lesson_id) if (deleted_teacher_layers == len(del_ids) and deleted_teacher_layers > 0) else _room(lesson_id)
            socketio.emit(
                "board_action",
                {
                    "lesson_id": lesson_id,
                    "action": "delete",
                    "strokes": del_ids,
                    "stroke_ids": del_ids,
                    "server_revision": server_rev,
                },
                room=target_room,
                namespace="/lesson",
                include_self=False,
            )
            socketio.emit(
                "board_ack",
                {
                    "lesson_id": lesson_id,
                    "action": "delete",
                    "stroke_ids": del_ids,
                    "revision": server_rev,
                    "status": "synced",
                },
                room=request.sid,
                namespace="/lesson",
            )
            return
        elif action == "clear":
            if role != "teacher":
                socketio.emit("whiteboard_error", {"message": "Очистка доски доступна только преподавателю"}, room=request.sid, namespace="/lesson")
                return
            target_page_id = data.get("page_id")
            cleared_ids = []
            if target_page_id:
                to_delete = [sid for sid, s in board_strokes.items() if s.get("page_id") == target_page_id]
                for sid in to_delete:
                    board_strokes.pop(sid, None)
                    cleared_ids.append(sid)
            else:
                cleared_ids = list(board_strokes.keys())
                _lesson_board_strokes[lesson_id] = {}
            _record_stroke_tombstones(lesson_id, cleared_ids)
            server_rev = _next_board_revision(lesson_id)
            _record_board_op(
                lesson_id,
                server_rev,
                "clear",
                {"action": "clear", "page_id": target_page_id, "layer": "student"},
            )
            _schedule_persist_cached_board_strokes(lesson_id)
            socketio.emit(
                "board_action",
                {
                    "lesson_id": lesson_id,
                    "action": "clear",
                    "page_id": target_page_id,
                    "server_revision": server_rev,
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
            socketio.emit(
                "board_ack",
                {
                    "lesson_id": lesson_id,
                    "action": "clear",
                    "revision": server_rev,
                    "status": "synced",
                },
                room=request.sid,
                namespace="/lesson",
            )
            return
        elif action in {"page_create", "page_delete", "page_rename", "page_bg"}:
            if role != "teacher":
                socketio.emit("whiteboard_error", {"message": "Управление страницами доступно только преподавателю"}, room=request.sid, namespace="/lesson")
                return
            if action == "page_create":
                new_page = data.get("page")
                if isinstance(new_page, dict) and new_page.get("id"):
                    pages = _load_cached_board_pages(lesson_id)
                    if not any(p.get("id") == new_page.get("id") for p in pages):
                        pages.append({
                            "id": str(new_page.get("id")),
                            "title": str(new_page.get("title") or f"Страница {len(pages) + 1}"),
                            "background": str(new_page.get("background") or "dots"),
                        })
                        _lesson_board_pages[lesson_id] = pages
                        _schedule_persist_cached_board_strokes(lesson_id)
            elif action == "page_delete":
                del_page_id = str(data.get("page_id") or "")
                if del_page_id:
                    pages = _load_cached_board_pages(lesson_id)
                    if len(pages) > 1:
                        _lesson_board_pages[lesson_id] = [p for p in pages if p.get("id") != del_page_id]
                        to_delete = [sid for sid, s in board_strokes.items() if s.get("page_id") == del_page_id]
                        for sid in to_delete:
                            board_strokes.pop(sid, None)
                        _record_stroke_tombstones(lesson_id, to_delete)
                        _schedule_persist_cached_board_strokes(lesson_id)
            elif action == "page_bg":
                bg_page_id = str(data.get("page_id") or "")
                bg_val = str(data.get("background") or "dots")
                if bg_page_id:
                    pages = _load_cached_board_pages(lesson_id)
                    for p in pages:
                        if p.get("id") == bg_page_id:
                            p["background"] = bg_val
                    _schedule_persist_cached_board_strokes(lesson_id)
            elif action == "page_rename":
                rn_page_id = str(data.get("page_id") or "")
                rn_title = str(data.get("title") or "").strip()
                if rn_page_id and rn_title:
                    pages = _load_cached_board_pages(lesson_id)
                    for p in pages:
                        if p.get("id") == rn_page_id:
                            p["title"] = rn_title[:120]
                    _schedule_persist_cached_board_strokes(lesson_id)

            server_rev = _next_board_revision(lesson_id)
            _record_board_op(
                lesson_id,
                server_rev,
                action,
                {
                    "action": action,
                    "page_id": data.get("page_id"),
                    "page": data.get("page"),
                    "title": data.get("title"),
                    "background": data.get("background"),
                    "layer": "student",
                },
            )
            socketio.emit(
                "board_action",
                {
                    "lesson_id": lesson_id,
                    "action": action,
                    "page_id": data.get("page_id"),
                    "page": data.get("page"),
                    "title": data.get("title"),
                    "background": data.get("background"),
                    "server_revision": server_rev,
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
            socketio.emit(
                "board_ack",
                {
                    "lesson_id": lesson_id,
                    "action": action,
                    "revision": server_rev,
                    "status": "synced",
                },
                room=request.sid,
                namespace="/lesson",
            )
            return
    @socketio.on("whiteboard_join", namespace="/lesson")
    def _on_whiteboard_join(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            _lesson, role = _get_lesson_auth(lesson_id)
            if not _lesson or not role:
                socketio.emit("whiteboard_error", {"message": "Доступ к уроку запрещён"}, room=request.sid, namespace="/lesson")
                return
            if role != "teacher" and is_user_banned_from_lesson(lesson_id, current_user.id):
                socketio.emit(
                    "lesson_kicked",
                    {
                        "lesson_id": lesson_id,
                        "user_id": current_user.id,
                        "message": "Вы исключены из этого урока преподавателем.",
                        "redirect_url": "/schedule",
                    },
                    room=request.sid,
                    namespace="/lesson",
                )
                from flask_socketio import disconnect
                disconnect()
                return
            from flask_socketio import join_room
            join_room(_room(lesson_id))
            join_room(f"lesson_{lesson_id}_user_{current_user.id}")
            if role == "teacher":
                join_room(_teacher_room(lesson_id))
            else:
                join_room(_student_room(lesson_id))
            skip_whiteboard_snapshot = isinstance(data, dict) and data.get("skip_whiteboard_snapshot") is True
            from app.lessons.whiteboard_service import board_payload, get_or_create_board, can_student_edit_page
            identity = _lesson_presence.setdefault(lesson_id, {}).setdefault(current_user.id, {})
            uinfo = _resolve_user_presence_info(current_user)
            identity.update({
                "user_id": current_user.id,
                "sid": request.sid,
                "role": role,
                "name": uinfo["name"],
                "school_class": uinfo["school_class"],
                "client_id": (data or {}).get("client_id"),
                "page_id": (data or {}).get("page_id"),
                "follow": bool((data or {}).get("follow")),
                "color": identity.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)],
            })
            if not skip_whiteboard_snapshot:
                board = get_or_create_board(lesson_id)
                snapshot_payload = board_payload(board)
                active_page_id = snapshot_payload.get("document", {}).get("active_page_id")
                ctrl = _room_control(lesson_id)
                if "document" in snapshot_payload and isinstance(snapshot_payload["document"], dict):
                    pres = snapshot_payload["document"].setdefault("presentation", {})
                    if isinstance(pres, dict):
                        doc_ctrl = pres.setdefault("control", {})
                        if isinstance(doc_ctrl, dict):
                            doc_ctrl.update(ctrl)
                snapshot_payload["permissions"] = {
                    "role": role,
                    "can_edit": role == "teacher" or (role == "student" and can_student_edit_page(snapshot_payload.get("document", {}), active_page_id)),
                    "can_present": role == "teacher",
                    "can_lock": role == "teacher",
                    "control": ctrl,
                }
                socketio.emit(
                    "whiteboard_snapshot",
                    {"lesson_id": lesson_id, **snapshot_payload},
                    room=request.sid,
                    namespace="/lesson",
                )
            socketio.emit(
                "lesson_presence",
                _presence_payload(lesson_id, list(_lesson_presence.get(lesson_id, {}).values())),
                room=_room(lesson_id),
                namespace="/lesson",
            )
            room_ui_list = _get_all_room_ui(lesson_id)
            for ui_payload in room_ui_list:
                if role != "teacher" and isinstance(ui_payload, dict):
                    win_id = ui_payload.get("window_id")
                    if win_id in {"teacher-task-bank-window", "teacher-notes-window", "lesson-info-window", "homework-window"}:
                        continue
                socketio.emit("lesson_room_ui_state", ui_payload, room=request.sid, namespace="/lesson")
            current_board_rev = _current_board_revision(lesson_id)
            raw_last_rev = (data or {}).get("last_board_revision")
            try:
                last_board_rev = int(raw_last_rev) if raw_last_rev is not None else 0
            except (TypeError, ValueError):
                last_board_rev = 0
            delta_ops = None
            if last_board_rev > 0 and current_board_rev >= last_board_rev:
                delta_ops = _get_board_ops_since(
                    lesson_id,
                    last_board_rev,
                    current_board_rev,
                    include_teacher=(role == "teacher"),
                )
            if delta_ops is not None:
                socketio.emit(
                    "board_delta_sync",
                    {
                        "lesson_id": lesson_id,
                        "base_revision": last_board_rev,
                        "current_revision": current_board_rev,
                        "ops": delta_ops,
                    },
                    room=request.sid,
                    namespace="/lesson",
                )
            else:
                board_strokes = list(_load_cached_board_strokes(lesson_id).values())
                if role != "teacher":
                    board_strokes = [s for s in board_strokes if isinstance(s, dict) and s.get("layer") != "teacher"]
                board_pages = _load_cached_board_pages(lesson_id)
                active_page_id = _load_cached_board_active_page(lesson_id)
                socketio.emit(
                    "board_snapshot",
                    {
                        "lesson_id": lesson_id,
                        "strokes": board_strokes,
                        "pages": board_pages,
                        "active_page_id": active_page_id,
                        "server_revision": current_board_rev,
                    },
                    room=request.sid,
                    namespace="/lesson",
                )
            active_locks = _prune_expired_object_locks(lesson_id)
            if active_locks:
                now_m = monotonic()
                now_ms = int(time() * 1000)
                grouped: dict[tuple[int, str, str], list[str]] = {}
                expires_by_key: dict[tuple[int, str, str], int] = {}
                for obj_id, info in active_locks.items():
                    key = (int(info.get("user_id") or 0), str(info.get("name") or "Участник"), str(info.get("drag_id") or ""))
                    grouped.setdefault(key, []).append(obj_id)
                    expires_by_key[key] = now_ms + max(0, int((float(info.get("expires_at") or now_m) - now_m) * 1000))
                for (lock_uid, lock_name, lock_drag_id), lock_ids in grouped.items():
                    if lock_uid == int(current_user.id):
                        continue
                    socketio.emit(
                        "board_object_lock",
                        {
                            "lesson_id": lesson_id,
                            "ids": lock_ids,
                            "user_id": lock_uid,
                            "name": lock_name,
                            "drag_id": lock_drag_id,
                            "expires_at": expires_by_key[(lock_uid, lock_name, lock_drag_id)],
                        },
                        room=request.sid,
                        namespace="/lesson",
                    )
            camera_state = _lesson_camera_state.get(lesson_id)
            if camera_state and role != "teacher" and ctrl.get("canvas_sync") is not False:
                socketio.emit("whiteboard_live_camera", camera_state, room=request.sid, namespace="/lesson")
            code_page_id = str((data or {}).get("page_id") or active_page_id or "page_1")
            code_state = _load_cached_code_state(lesson_id, page_id=code_page_id)
            if code_state:
                socketio.emit("lesson_code_snapshot", {"lesson_id": lesson_id, **code_state, "page_id": code_page_id}, room=request.sid, namespace="/lesson")
        except Exception as error:
            logger.warning("whiteboard_join failed: %s", error)
        finally:
            _release_socket_db_session()

    @socketio.on("kick_participant", namespace="/lesson")
    def _on_kick_participant(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        lesson_id = (data or {}).get("lesson_id")
        target_user_id = (data or {}).get("user_id")
        if not lesson_id or not target_user_id:
            return
        try:
            lesson_id = int(lesson_id)
            target_user_id = int(target_user_id)
        except (TypeError, ValueError):
            return
        if target_user_id == current_user.id:
            return
        try:
            from app.lessons.routes import _whiteboard_access
            _lesson, role = _whiteboard_access(lesson_id)
            if role != "teacher":
                return
        except Exception:
            return

        # 1. Authoritative DB ban
        from core.db_models import LessonParticipantBan, utc_now
        try:
            existing_ban = LessonParticipantBan.query.filter_by(
                lesson_id=lesson_id,
                user_id=target_user_id,
                is_active=True,
            ).first()
            if not existing_ban:
                new_ban = LessonParticipantBan(
                    lesson_id=lesson_id,
                    user_id=target_user_id,
                    banned_by_user_id=current_user.id,
                    is_active=True,
                    banned_at=utc_now(),
                )
                db.session.add(new_ban)
                db.session.commit()
        except Exception as ban_err:
            db.session.rollback()
            logger.warning("Failed to persist LessonParticipantBan: %s", ban_err)

        # 2. Redis ban set
        try:
            from app.runtime_state import get_redis_client
            client = get_redis_client()
            if client:
                client.sadd(f"lesson:{lesson_id}:banned_users", str(target_user_id))
        except Exception as red_err:
            logger.warning("Failed to set Redis ban: %s", red_err)

        # 3. LiveKit participant ejection if enabled
        try:
            from app.services.livekit_service import LiveKitService
            LiveKitService.admin_remove_participant(
                room_name=f"lesson-{lesson_id}",
                identity=f"user-{target_user_id}",
            )
        except Exception as lk_err:
            logger.debug("LiveKit admin_remove_participant: %s", lk_err)

        from app.runtime_state import smembers, hdel, delete
        conn_sids = set(smembers(_connections_key(lesson_id, target_user_id)) or [])
        target_info = _lesson_presence.get(lesson_id, {}).pop(target_user_id, None)
        if target_info and target_info.get("sid"):
            conn_sids.add(target_info["sid"])

        kick_payload = {
            "lesson_id": lesson_id,
            "user_id": target_user_id,
            "message": "Преподаватель завершил ваше участие в этом уроке.",
            "redirect_url": "/schedule",
        }
        for sid in conn_sids:
            try:
                socketio.emit("lesson_kicked", kick_payload, room=sid, namespace="/lesson")
            except Exception:
                pass
        socketio.emit("lesson_kicked", kick_payload, room=f"lesson_{lesson_id}_user_{target_user_id}", namespace="/lesson")
        socketio.emit("lesson_kicked", kick_payload, room=f"lesson-{lesson_id}", namespace="/lesson")
        socketio.emit("lesson_kicked", kick_payload, room=_room(lesson_id), namespace="/lesson")

        server = getattr(socketio, 'server', None)
        def _deferred_disconnect():
            import time
            time.sleep(0.6)
            for sid in conn_sids:
                try:
                    if server:
                        server.disconnect(sid, namespace="/lesson")
                    else:
                        socketio.disconnect(sid=sid, namespace="/lesson")
                except Exception:
                    pass
        import threading
        threading.Thread(target=_deferred_disconnect, daemon=True).start()

        hdel(_presence_key(lesson_id), str(target_user_id))
        delete(_connections_key(lesson_id, target_user_id))
        if lesson_id in _lesson_presence:
            _lesson_presence[lesson_id].pop(target_user_id, None)

        presence_list = _prune_stale_connections(lesson_id)
        socketio.emit(
            "lesson_presence",
            _presence_payload(lesson_id, presence_list),
            room=_room(lesson_id),
            namespace="/lesson",
        )

    @socketio.on("unban_participant", namespace="/lesson")
    def _on_unban_participant(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        lesson_id = (data or {}).get("lesson_id")
        target_user_id = (data or {}).get("user_id")
        if not lesson_id or not target_user_id:
            return
        try:
            lesson_id = int(lesson_id)
            target_user_id = int(target_user_id)
        except (TypeError, ValueError):
            return
        try:
            from app.lessons.routes import _whiteboard_access
            _lesson, role = _whiteboard_access(lesson_id)
            if role != "teacher":
                return
        except Exception:
            return

        from core.db_models import LessonParticipantBan, utc_now
        try:
            active_bans = LessonParticipantBan.query.filter_by(
                lesson_id=lesson_id,
                user_id=target_user_id,
                is_active=True,
            ).all()
            for b in active_bans:
                b.is_active = False
                b.unbanned_at = utc_now()
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning("Failed to deactivate LessonParticipantBan: %s", e)

        try:
            from app.runtime_state import get_redis_client
            client = get_redis_client()
            if client:
                client.srem(f"lesson:{lesson_id}:banned_users", str(target_user_id))
        except Exception as e:
            logger.warning("Failed to srem from Redis banned set: %s", e)

        socketio.emit(
            "lesson_unbanned",
            {"lesson_id": lesson_id, "user_id": target_user_id},
            room=_room(lesson_id),
            namespace="/lesson",
        )
        emit_lesson_presence(lesson_id)

    @socketio.on("lesson_room_ui", namespace="/lesson")
    def _on_lesson_room_ui(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            role = (_lesson_presence.get(lesson_id, {}).get(current_user.id) or {}).get("role")
            if not role:
                _lesson, role = _get_lesson_auth(lesson_id)
            if not role:
                socketio.emit("whiteboard_error", {"message": "Доступ к уроку запрещён"}, room=request.sid, namespace="/lesson")
                return
            kind = str((data or {}).get("kind") or "")

            standard_kinds = {"mode", "window", "window_layout", "window_order", "run", "run_start", "terminal_output", "terminal_tab", "terminal_scroll", "terminal_selection", "terminal_drawer_state", "turtle_viewport_state", "text_selection", "window_presence", "notes_preview", "focus_suggestion_ack"}
            tracer_kinds = {"tracer_state", "tracer_window", "tracer_run", "tracer_breakpoint", "tracer_step", "tracer_input_submit", "tracer_restart"}
            orbit_kinds = {
                "orbit_beacon", "orbit_stamp", "orbit_stamp_move", "orbit_stamp_remove",
                "orbit_sticky", "orbit_sticky_input", "orbit_sticky_move", "orbit_sticky_remove",
                "orbit_timer_sync", "orbit_calc_sync", "orbit_laser", "orbit_laser_stop", "orbit_cheat_sync"
            }
            teacher_master_kinds = {
                "focus_board", "freeze_student", "free_mode", "freeze", "teacher_stamp", "teacher_hint",
                "blitz_start", "blitz_update", "blitz_end", "teacher_answer_vis", "task_switch",
                "show_here", "focus_suggestion", "set_focus", "terminal_close", "notes_focus", "notes_preview_request", "window_presence_request"
            }

            if kind not in (standard_kinds | orbit_kinds | teacher_master_kinds | tracer_kinds):
                return

            if kind == "window_presence":
                if role != "student":
                    return
                allowed_presence = {"code-window", "terminal-window", "tracer-window", "notes-window", "theory-window", "task-window", "files-window", "video-window"}
                raw_windows = (data or {}).get("windows")
                if not isinstance(raw_windows, list) or len(raw_windows) > len(allowed_presence):
                    return
                windows = []
                for item in raw_windows:
                    if not isinstance(item, dict) or item.get("id") not in allowed_presence:
                        return
                    if item.get("status") not in {"open", "minimized", "closed"}:
                        return
                    windows.append({"id": item["id"], "status": item["status"], "page_id": str(item.get("page_id") or "")[:64]})
                socketio.emit("lesson_window_presence", {"lesson_id": lesson_id, "user_id": current_user.id,
                    "name": str(getattr(current_user, "username", "Ученик"))[:80], "windows": windows},
                    room=_teacher_room(lesson_id), namespace="/lesson")
                return

            if kind == "notes_preview":
                if role != "student":
                    return
                raw = data or {}
                client_id = str(raw.get("client_id") or "")
                insert = raw.get("insert")
                if not isinstance(insert, str) or len(insert) > 20000 or not (1 <= len(client_id) <= 64):
                    return
                try:
                    seq = int(raw.get("seq"))
                    start = int(raw.get("start"))
                    delete_count = int(raw.get("delete_count"))
                except (TypeError, ValueError):
                    return
                if not (0 < seq <= 1000000 and 0 <= start <= 20000 and 0 <= delete_count <= 20000):
                    return
                socketio.emit("lesson_student_notes_preview", {
                    "lesson_id": lesson_id, "client_id": client_id, "seq": seq,
                    "start": start, "delete_count": delete_count, "insert": insert,
                    "snapshot": bool(raw.get("snapshot")), "sent_at": raw.get("sent_at"),
                }, room=_teacher_room(lesson_id), namespace="/lesson")
                return

            if kind == "notes_preview_request":
                if role != "teacher":
                    return
                socketio.emit("lesson_notes_preview_request", {"lesson_id": lesson_id},
                    room=_student_room(lesson_id), namespace="/lesson")
                return

            control = _room_control(lesson_id)
            win_mode = control.get("windows_mode") or ("independent" if control.get("windows_sync") is False else "teacher")
            is_student_run = (
                role == "student"
                and control.get("student_code_editing")
                and not control.get("freeze_student")
                and kind in {"run", "run_start", "terminal_output", "terminal_tab", "turtle_viewport_state"}
            )
            is_student_tracer = (
                role == "student"
                and not control.get("freeze_student")
                and kind in tracer_kinds
            )
            is_terminal_presence = role == "student" and not control.get("freeze_student") and kind in {"terminal_scroll", "terminal_selection"}
            is_shared_selection = role == "student" and not control.get("freeze_student") and kind == "text_selection"
            is_tracer_action = kind in tracer_kinds
            is_window_action = kind in {"window", "window_layout", "window_order"}
            is_orbit_action = kind in orbit_kinds
            is_ack_action = kind in {"focus_suggestion_ack"}
            is_teacher_action = kind in teacher_master_kinds
            is_teacher_user = (role == "teacher")

            if is_teacher_action and not is_teacher_user:
                socketio.emit("whiteboard_error", {"message": "Недостаточно прав: действие доступно только преподавателю"}, room=request.sid, namespace="/lesson")
                return

            if role == "student" and is_tracer_action and control.get("freeze_student"):
                socketio.emit("whiteboard_error", {"message": "Действия заблокированы преподавателем"}, room=request.sid, namespace="/lesson")
                return

            if is_window_action:
                target_win = str((data or {}).get("window_id") or "")
                if target_win in {"teacher-task-bank-window", "teacher-notes-window", "lesson-info-window", "homework-window"}:
                    return  # Defense-in-depth: Private teacher windows are strictly never broadcast
                if target_win != "tracer-window":
                    if win_mode == "independent":
                        return
                    if win_mode == "teacher" and not is_teacher_user:
                        socketio.emit("whiteboard_error", {"message": "Управление окнами закреплено за преподавателем"}, room=request.sid, namespace="/lesson")
                        return
                    if win_mode == "student" and is_teacher_user:
                        socketio.emit("whiteboard_error", {"message": "Управление окнами передано ученику"}, room=request.sid, namespace="/lesson")
                        return
                    if kind == "window_layout":
                        if control.get("window_positions_sync") is False:
                            return
                        try:
                            if "left" in (data or {}) and (data or {})["left"] is not None:
                                (data or {})["left"] = int(round(float((data or {})["left"])))
                            if "top" in (data or {}) and (data or {})["top"] is not None:
                                (data or {})["top"] = int(round(float((data or {})["top"])))
                            if "width" in (data or {}) and (data or {})["width"] is not None:
                                (data or {})["width"] = max(100, int(round(float((data or {})["width"]))))
                            if "height" in (data or {}) and (data or {})["height"] is not None:
                                (data or {})["height"] = max(80, int(round(float((data or {})["height"]))))
                            for norm_key in ("rx", "ry", "rw", "rh"):
                                if norm_key in (data or {}) and (data or {})[norm_key] is not None:
                                    nval = float((data or {})[norm_key])
                                    if not math.isfinite(nval):
                                        (data or {}).pop(norm_key, None)
                                    else:
                                        (data or {})[norm_key] = round(max(0.0, min(1.0, nval)), 4)
                        except (ValueError, TypeError):
                            return
                    allowed_ctrl = control.get("windows_allowed")
                    if allowed_ctrl and target_win not in allowed_ctrl and not is_teacher_user:
                        return

            if not (is_window_action or is_student_run or is_student_tracer or is_terminal_presence or is_shared_selection or is_orbit_action or is_teacher_user or is_ack_action):
                socketio.emit("whiteboard_error", {"message": "Недостаточно прав для управления интерфейсом комнаты"}, room=request.sid, namespace="/lesson")
                return

            if kind == "mode" and not _teacher_control_enabled(control, "teacher_controls_mode"):
                return

            payload = {"lesson_id": lesson_id, "kind": kind, "updated_at": int(time() * 1000)}
            allowed_windows = {
                "task-window", "terminal-window", "code-window",
                "notes-window", "theory-window", "reference-window", "files-window",
                "tracer-window"
            }
            if kind == "mode":
                mode = str((data or {}).get("mode") or "code")
                if mode not in {"code", "board"}:
                    return
                payload["mode"] = mode
            elif kind == "window":
                window_id = str((data or {}).get("window_id") or "")[:64]
                action = str((data or {}).get("action") or "")
                if window_id not in allowed_windows or action not in {"open", "minimize"}:
                    return
                payload.update({"window_id": window_id, "action": action})
            elif kind == "window_order":
                window_id = str((data or {}).get("window_id") or "")[:64]
                if window_id not in allowed_windows:
                    return
                payload["window_id"] = window_id
            elif kind == "window_layout":
                window_id = str((data or {}).get("window_id") or "")[:64]
                if window_id not in allowed_windows:
                    return
                phase = str((data or {}).get("phase") or ("move" if (data or {}).get("transient") else "commit"))
                payload.update({
                    "window_id": window_id,
                    "phase": phase,
                    "left": (data or {}).get("left"),
                    "top": (data or {}).get("top"),
                    "width": (data or {}).get("width"),
                    "height": (data or {}).get("height"),
                    "is_maximized": bool((data or {}).get("is_maximized")),
                })
                for norm_key in ("rx", "ry", "rw", "rh"):
                    if norm_key in (data or {}) and (data or {})[norm_key] is not None:
                        try:
                            nval = float((data or {})[norm_key])
                            if math.isfinite(nval):
                                payload[norm_key] = round(max(0.0, min(1.0, nval)), 4)
                        except (ValueError, TypeError):
                            pass
                if "drag_id" in (data or {}):
                    payload["drag_id"] = str((data or {}).get("drag_id"))[:64]
                if "seq" in (data or {}):
                    try:
                        payload["seq"] = int((data or {}).get("seq"))
                    except (ValueError, TypeError):
                        pass
                if "transient" in (data or {}):
                    payload["transient"] = bool((data or {}).get("transient"))
            elif kind == "terminal_tab":
                tab = str((data or {}).get("tab") or "output")[:32]
                if tab not in {"output", "problems"}:
                    return
                payload["tab"] = tab
            elif kind in {"terminal_scroll", "terminal_selection"}:
                payload["run_id"] = str((data or {}).get("run_id") or "")[:64]
                payload["page_id"] = str((data or {}).get("page_id") or "")[:64]
                payload["client_id"] = str((data or {}).get("client_id") or "")[:64]
                try:
                    payload["seq"] = max(0, min(int((data or {}).get("seq") or 0), 2**31 - 1))
                except (TypeError, ValueError):
                    return
                if not payload["run_id"] or not payload["page_id"]:
                    return
                if kind == "terminal_scroll":
                    try:
                        payload["ratio"] = max(0.0, min(1.0, float((data or {}).get("ratio", 0))))
                    except (TypeError, ValueError):
                        return
                else:
                    payload["clear"] = bool((data or {}).get("clear"))
                    start, end = (data or {}).get("start"), (data or {}).get("end")
                    if payload["clear"]:
                        payload.update({"start": None, "end": None})
                    else:
                        try:
                            start, end = int(start), int(end)
                        except (TypeError, ValueError):
                            return
                        quote = (data or {}).get("quote")
                        prefix = (data or {}).get("prefix", "")
                        suffix = (data or {}).get("suffix", "")
                        if not (0 <= start < end <= 200000) or not isinstance(quote, str) or not quote.strip() or len(quote) > 2000 or end - start != len(quote):
                            return
                        if not isinstance(prefix, str) or not isinstance(suffix, str) or len(prefix) > 64 or len(suffix) > 64:
                            return
                        payload.update({"start": start, "end": end, "quote": quote, "prefix": prefix, "suffix": suffix})
                    payload["author"] = str(getattr(current_user, "username", None) or "Участник")[:80]
                    payload["author_role"] = role
            elif kind == "text_selection":
                raw = data or {}
                surface = str(raw.get("surface") or "")
                if surface not in {"notes", "theory"}:
                    return
                clear = bool(raw.get("clear"))
                payload.update({
                    "surface": surface,
                    "clear": clear,
                    "author": str(getattr(current_user, "username", None) or ("Преподаватель" if role == "teacher" else "Ученик"))[:80],
                    "author_role": role,
                    "sender_id": str(current_user.id),
                    "client_id": str(raw.get("client_id") or "")[:64],
                })
                try:
                    payload["seq"] = max(0, min(int(raw.get("seq") or 0), 2**31 - 1))
                except (TypeError, ValueError):
                    return
                if clear:
                    if surface == "notes":
                        payload.update({"start": 0, "end": 0, "quote": ""})
                    else:
                        payload.update({"fragment_id": str(raw.get("fragment_id") or "")[:64], "quote": ""})
                elif surface == "notes":
                    try:
                        start, end = int(raw.get("start")), int(raw.get("end"))
                    except (TypeError, ValueError):
                        return
                    quote = raw.get("quote")
                    if not isinstance(quote, str) or not quote.strip() or len(quote) > 2000 or not (0 <= start < end <= 20000) or end - start != len(quote):
                        return
                    prefix, suffix = raw.get("prefix", ""), raw.get("suffix", "")
                    if not isinstance(prefix, str) or not isinstance(suffix, str) or len(prefix) > 64 or len(suffix) > 64:
                        return
                    payload.update({"start": start, "end": end, "quote": quote, "prefix": prefix, "suffix": suffix})
                else:
                    fragment_id = str(raw.get("fragment_id") or "")[:64]
                    try:
                        start = int(raw.get("selection_start"))
                        end = int(raw.get("selection_end"))
                    except (TypeError, ValueError):
                        return
                    fingerprint = raw.get("text_fingerprint")
                    if not fragment_id or not isinstance(fingerprint, str) or len(fingerprint) > 24:
                        return
                    text_length, separator, text_hash = fingerprint.partition(":")
                    if (not separator or not text_length.isdigit() or not text_hash
                            or len(text_hash) > 8 or any(char not in "0123456789abcdef" for char in text_hash)):
                        return
                    if not (0 <= start < end <= 200000 and end <= int(text_length)):
                        return
                    from app.models import Lesson
                    from app.lessons.routes import _lesson_studio_state
                    lesson = Lesson.query.get(lesson_id)
                    fragments = (_lesson_studio_state(lesson).get("theory_os") or {}).get("fragments", []) if lesson else []
                    if not any(isinstance(fragment, dict) and str(fragment.get("id")) == fragment_id and fragment.get("revealed") for fragment in fragments):
                        return
                    payload.update({
                        "fragment_id": fragment_id,
                        "selection_start": start,
                        "selection_end": end,
                        "text_fingerprint": fingerprint,
                    })
            elif kind == "notes_focus":
                try:
                    start = int((data or {}).get("start", 0))
                    end = int((data or {}).get("end", 0))
                except (TypeError, ValueError):
                    return
                if not (0 <= start <= end <= 20000):
                    return
                payload.update({"start": start, "end": end, "clear": bool((data or {}).get("clear")),
                                "author": str(getattr(current_user, "username", None) or "Преподаватель")[:80]})
            elif kind == "terminal_output":
                raw = data or {}
                out_payload = {
                    "file_name": str(raw.get("file_name") or "main.py")[:120],
                    "output": str(raw.get("output") or "")[:200000],
                    "stdout": str(raw.get("stdout") or "")[:200000],
                    "stderr": str(raw.get("stderr") or "")[:200000],
                    "duration": str(raw.get("duration") or "")[:32],
                    "exit_code": int(raw.get("exit_code") or 0),
                    "is_error": bool(raw.get("is_error")),
                    "engine": str(raw.get("engine") or "")[:32],
                    "python_version": str(raw.get("python_version") or "")[:32],
                    "output_truncated": bool(raw.get("output_truncated")),
                }
                if raw.get("time_ms") is not None:
                    try:
                        out_payload["time_ms"] = max(0, min(int(raw["time_ms"]), 600000))
                    except (TypeError, ValueError):
                        pass
                if raw.get("step_k") is not None:
                    try:
                        out_payload["step_k"] = max(0, min(int(raw["step_k"]), 500))
                    except (TypeError, ValueError):
                        pass
                # Relay Turtle vector/image fields separately from text limits (supports 40k+ dots).
                raw_turtle_data = raw.get("turtle_data")
                if isinstance(raw_turtle_data, dict):
                    try:
                        encoded_td = json.dumps(raw_turtle_data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                        if len(encoded_td) <= 12 * 1024 * 1024:
                            out_payload["turtle_data"] = raw_turtle_data
                    except (TypeError, ValueError):
                        pass
                raw_turtle_svg = raw.get("turtle_svg")
                if isinstance(raw_turtle_svg, str) and len(raw_turtle_svg) <= 4 * 1024 * 1024:
                    out_payload["turtle_svg"] = raw_turtle_svg
                raw_turtle_png = raw.get("turtle_png") or raw.get("turtle_image_b64")
                if isinstance(raw_turtle_png, str) and len(raw_turtle_png) <= 8 * 1024 * 1024:
                    out_payload["turtle_png"] = raw_turtle_png
                    out_payload["turtle_image_b64"] = raw_turtle_png
                    out_payload["turtle_mime"] = str(raw.get("turtle_mime") or raw.get("turtle_image_mime") or "image/png")[:64]
                payload.update(out_payload)
            elif kind == "turtle_viewport_state":
                raw = data or {}
                tv_payload: dict[str, Any] = {
                    "file_name": str(raw.get("file_name") or "main.py")[:120],
                    "final": bool(raw.get("final")),
                }
                if raw.get("page_id"):
                    tv_payload["page_id"] = str(raw["page_id"])[:64]
                if raw.get("zoom") is not None:
                    try:
                        z = float(raw["zoom"])
                        if math.isfinite(z):
                            tv_payload["zoom"] = max(0.25, min(20.0, round(z, 4)))
                    except (TypeError, ValueError):
                        pass
                for coord_key in ("panX", "panY"):
                    if raw.get(coord_key) is not None:
                        try:
                            v = float(raw[coord_key])
                            if math.isfinite(v):
                                tv_payload[coord_key] = max(-100000.0, min(100000.0, round(v, 2)))
                        except (TypeError, ValueError):
                            pass
                if "showGrid" in raw:
                    tv_payload["showGrid"] = bool(raw.get("showGrid"))
                if raw.get("stepK") is not None:
                    try:
                        tv_payload["stepK"] = max(0, min(500, int(raw["stepK"])))
                    except (TypeError, ValueError):
                        pass
                tv_payload["initiator_id"] = current_user.id
                payload.update(tv_payload)
            elif kind in {"run", "run_start"}:
                code = str((data or {}).get("code") or "")[:100000]
                payload.update({"file_name": str((data or {}).get("file_name") or "main.py")[:120], "code": code})
            if kind in {"run", "run_start", "terminal_output", "turtle_viewport_state"}:
                if (data or {}).get("page_id"):
                    payload["page_id"] = str(data["page_id"])[:64]
                if (data or {}).get("run_id"):
                    payload["run_id"] = str(data["run_id"])[:64]
                payload["initiator_id"] = current_user.id
            elif kind in tracer_kinds:
                if (data or {}).get("page_id"):
                    payload["page_id"] = str(data["page_id"])[:96]
                if (data or {}).get("step") is not None:
                    payload["step"] = int(data["step"])
                if (data or {}).get("playing") is not None:
                    payload["playing"] = bool(data["playing"])
                if (data or {}).get("speed") is not None:
                    try:
                        payload["speed"] = float(data["speed"])
                    except (ValueError, TypeError):
                        payload["speed"] = 1.0
                if "file_name" in (data or {}):
                    payload["file_name"] = str(data["file_name"] or "main.py")[:120]
                if "is_open" in (data or {}):
                    payload["is_open"] = bool(data["is_open"])
                if "is_detached" in (data or {}):
                    payload["is_detached"] = bool(data["is_detached"])
                if "code" in (data or {}):
                    payload["code"] = str(data["code"] or "")[:100000]
                if "run_id" in (data or {}):
                    payload["run_id"] = str(data["run_id"])[:64]
                if kind == "tracer_state" and role == "teacher" and (data or {}).get("error"):
                    payload["error"] = str(data["error"])[:500]
                if kind == "tracer_state" and role == "teacher":
                    if "waiting_input" in (data or {}):
                        payload["waiting_input"] = bool(data["waiting_input"])
                    if "input_prompt" in (data or {}):
                        payload["input_prompt"] = str(data["input_prompt"] or "")[:500]
                    if "input_line" in (data or {}) and data["input_line"] is not None:
                        try:
                            payload["input_line"] = max(1, min(int(data["input_line"]), 50000))
                        except (ValueError, TypeError):
                            pass
                if kind == "tracer_state" and role == "teacher" and isinstance((data or {}).get("frames"), list):
                    frames = data["frames"]
                    if len(frames) <= 1000:
                        try:
                            encoded_frames = json.dumps(frames, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                            if len(encoded_frames) <= 700000:
                                payload["frames"] = frames
                        except (TypeError, ValueError):
                            pass
                if "seq" in (data or {}):
                    try:
                        payload["seq"] = int(data["seq"])
                    except (ValueError, TypeError):
                        pass
                if "breakpoints" in (data or {}):
                    raw_bp = data.get("breakpoints")
                    if isinstance(raw_bp, (list, tuple, set)):
                        bps = []
                        for b in raw_bp:
                            try:
                                num = int(b)
                                if 1 <= num <= 50000:
                                    bps.append(num)
                            except (ValueError, TypeError):
                                pass
                        payload["breakpoints"] = bps[:500]
                if "inputs" in (data or {}):
                    raw_in = data.get("inputs")
                    if isinstance(raw_in, (list, tuple)):
                        payload["inputs"] = [str(x)[:200] for x in raw_in[:100]]
                if "input_val" in (data or {}):
                    payload["input_val"] = str(data["input_val"])[:500]
                if "action" in (data or {}):
                    payload["action"] = str(data["action"])[:32]
                if "line" in (data or {}):
                    try:
                        payload["line"] = int(data["line"])
                    except (ValueError, TypeError):
                        pass
            else:
                # Orbit and Master actions
                uinfo = _resolve_user_presence_info(current_user)
                payload["author"] = str((data or {}).get("author") or uinfo.get("name") or "Участник")[:60]
                payload["author_role"] = role
                for field in (
                    "id", "action", "x", "y", "maxW", "maxH", "left", "top",
                    "worldX", "worldY", "isBoard",
                    "label", "type", "typeClass", "icon", "iconClass", "color",
                    "text", "expr", "val", "points", "duration", "started_at",
                    "remaining", "hint", "tier", "visible", "answer", "task_id",
                    "seconds", "isRunning", "isOpen", "mode", "user_name",
                    "is_frozen", "freeze_student", "target_focus", "target_user_id",
                    "command_id", "created_at", "page_id", "file_name"
                ):
                    if field in (data or {}):
                        payload[field] = data[field]

            # Persistence management for room_ui state
            persistent_state_kinds = {"orbit_stamp", "teacher_stamp", "orbit_sticky", "orbit_timer_sync", "orbit_calc_sync", "orbit_cheat_sync", "blitz_start", "teacher_answer_vis"}
            if kind in persistent_state_kinds:
                action = str(payload.get("action") or "")
                if action == "close":
                    if kind == "orbit_timer_sync":
                        _remove_room_ui_state(lesson_id, "timer")
                    elif kind == "orbit_calc_sync":
                        _remove_room_ui_state(lesson_id, "calc")
                    elif kind == "orbit_cheat_sync":
                        _remove_room_ui_state(lesson_id, "cheat")
                else:
                    item_id = str(payload.get("id") or "default")
                    state_key = (
                        "blitz" if kind == "blitz_start"
                        else "timer" if kind == "orbit_timer_sync"
                        else "calc" if kind == "orbit_calc_sync"
                        else "cheat" if kind == "orbit_cheat_sync"
                        else "answer_vis" if kind == "teacher_answer_vis"
                        else f"{kind}:{item_id}"
                    )
                    _save_room_ui_state(lesson_id, state_key, payload)
            elif kind in {"orbit_stamp_move", "orbit_sticky_move", "orbit_sticky_input"}:
                base_kind = "orbit_stamp" if "stamp" in kind else "orbit_sticky"
                item_id = str(payload.get("id") or "default")
                state_key = f"{base_kind}:{item_id}"
                room_state = _lesson_room_ui.setdefault(lesson_id, {})
                if state_key in room_state:
                    room_state[state_key].update(payload)
                    _save_room_ui_state(lesson_id, state_key, room_state[state_key])
            elif kind in {"orbit_stamp_remove", "orbit_sticky_remove", "blitz_end"}:
                if kind == "blitz_end":
                    _remove_room_ui_state(lesson_id, "blitz")
                else:
                    item_id = str(payload.get("id") or "default")
                    _remove_room_ui_state(lesson_id, f"orbit_stamp:{item_id}")
                    _remove_room_ui_state(lesson_id, f"teacher_stamp:{item_id}")
                    _remove_room_ui_state(lesson_id, f"orbit_sticky:{item_id}")
            elif kind in {"mode", "terminal_output", "terminal_tab", "window", "window_layout", "window_order", "tracer_state", "tracer_window", "tracer_run", "tracer_breakpoint", "tracer_restart"}:
                if kind == "tracer_breakpoint":
                    curr_tracer = _lesson_room_ui.get(lesson_id, {}).get("tracer_state")
                    if curr_tracer:
                        curr_tracer["breakpoints"] = payload.get("breakpoints", [])
                        _save_room_ui_state(lesson_id, "tracer_state", curr_tracer)
                    else:
                        _save_room_ui_state(lesson_id, "tracer_state", {"kind": "tracer_state", "breakpoints": payload.get("breakpoints", []), "lesson_id": lesson_id})
                elif kind == "tracer_restart":
                    _remove_room_ui_state(lesson_id, "tracer_restart")
                else:
                    is_transient_layout = (kind == "window_layout" and payload.get("phase") in {"move", "resize"})
                    if not is_transient_layout:
                        state_key = (
                            "mode" if kind == "mode"
                            else "terminal_output" if kind == "terminal_output"
                            else "terminal_tab" if kind == "terminal_tab"
                            else "tracer_state" if kind == "tracer_state"
                            else "tracer_window" if kind == "tracer_window"
                            else "tracer_run" if kind == "tracer_run"
                            else "tracer_restart" if kind == "tracer_restart"
                            else "window_order" if kind == "window_order"
                            else f"window_layout:{payload.get('window_id', 'main')}" if kind == "window_layout"
                            else f"window:{payload.get('window_id', 'main')}"
                        )
                        state_payload = payload
                        if kind == "terminal_output" and ("turtle_data" in payload or "turtle_png" in payload or "turtle_svg" in payload):
                            # Avoid bloating Redis hash snapshots with multi-MB vector/image payloads; live room emits full payload.
                            td = payload.get("turtle_data")
                            keep_td = False
                            if isinstance(td, dict):
                                try:
                                    keep_td = len(json.dumps(td, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) <= 512 * 1024
                                except (TypeError, ValueError):
                                    keep_td = False
                            if not keep_td:
                                state_payload = {
                                    k: v for k, v in payload.items()
                                    if k not in {"turtle_data", "turtle_png", "turtle_image_b64", "turtle_svg"}
                                }
                                state_payload["turtle_omitted"] = True
                        if kind == "tracer_state" and "frames" not in payload:
                            previous = _lesson_room_ui.get(lesson_id, {}).get("tracer_state") or {}
                            if previous.get("run_id") == payload.get("run_id") and previous.get("frames"):
                                state_payload = {**previous, **payload}
                        _save_room_ui_state(lesson_id, state_key, state_payload)
            elif kind in {"freeze_student", "freeze"}:
                val = (data or {}).get("is_frozen")
                if val is None:
                    val = (data or {}).get("freeze_student")
                if val is None:
                    val = payload.get("is_frozen")
                if val is None:
                    val = True if kind == "freeze_student" else False
                is_frozen = bool(val)
                if is_frozen:
                    payload["is_frozen"] = True
                    payload["freeze_student"] = True
                    _save_room_ui_state(lesson_id, "freeze", payload)
                else:
                    payload["is_frozen"] = False
                    payload["freeze_student"] = False
                    _remove_room_ui_state(lesson_id, "freeze")
                if lesson_id in _lesson_control_cache:
                    ts, c = _lesson_control_cache[lesson_id]
                    c["freeze_student"] = is_frozen
                    c["is_frozen"] = is_frozen
                    _lesson_control_cache[lesson_id] = (ts, c)
                else:
                    _lesson_control_cache.pop(lesson_id, None)
            elif kind == "free_mode":
                payload["is_frozen"] = False
                payload["freeze_student"] = False
                _remove_room_ui_state(lesson_id, "freeze")
                if lesson_id in _lesson_control_cache:
                    ts, c = _lesson_control_cache[lesson_id]
                    c["freeze_student"] = False
                    c["is_frozen"] = False
                    _lesson_control_cache[lesson_id] = (ts, c)
                else:
                    _lesson_control_cache.pop(lesson_id, None)

            emit_room = _room(lesson_id)
            if kind in {"terminal_scroll", "terminal_selection", "text_selection"}:
                emit_room = _student_room(lesson_id) if role == "teacher" else _teacher_room(lesson_id)
            socketio.emit("lesson_room_ui", payload, room=emit_room, namespace="/lesson", include_self=False)
        except Exception as error:
            logger.warning("lesson_room_ui failed: %s", error)
        finally:
            _release_socket_db_session()

    @socketio.on("lesson_code_join", namespace="/lesson")
    def _on_lesson_code_join(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            page_id = str((data or {}).get("page_id") or "page_1")
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if identity:
                role = identity.get("role", "student")
            else:
                _lesson, role = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access(lesson_id)
            incoming_code = str((data or {}).get("code") or "")[:100000]
            incoming_file = str((data or {}).get("file_name") or "main.py")[:120]
            incoming_files = (data or {}).get("files")
            incoming_tabs = (data or {}).get("open_tabs")

            current = _load_cached_code_state(lesson_id, page_id=page_id)

            if role == "parent":
                if current:
                    socketio.emit("lesson_code_snapshot", {"lesson_id": lesson_id, "page_id": page_id, **current}, room=request.sid, namespace="/lesson")
                return

            is_teacher = role in ("teacher", "tutor")
            is_empty_default = (
                isinstance(current, dict)
                and current.get("files") == {"main.py": ""}
                and int(current.get("revision") or 1) <= 1
                and not current.get("code")
            )
            if current is None or (is_teacher and is_empty_default and (incoming_files or incoming_code)):
                initial_files = {}
                if isinstance(incoming_files, dict) and incoming_files:
                    initial_files = {str(k)[:120]: str(v)[:100000] for k, v in incoming_files.items()}
                elif incoming_code:
                    initial_files[incoming_file] = incoming_code
                else:
                    initial_files["main.py"] = ""

                initial_tabs = [incoming_file]
                if isinstance(incoming_tabs, list) and incoming_tabs:
                    initial_tabs = [str(t)[:120] for t in incoming_tabs if str(t)[:120] in initial_files]
                if not initial_tabs:
                    initial_tabs = list(initial_files.keys())[:1]

                current = {
                    "file_name": incoming_file,
                    "code": initial_files.get(incoming_file, incoming_code),
                    "files": initial_files,
                    "open_tabs": initial_tabs,
                    "active_file": incoming_file,
                    "revision": 1,
                    "version": 1,
                    "updated_at": int(time() * 1000),
                    "last_modified_by": current_user.id,
                }
                _update_cached_code_state(lesson_id, current, page_id=page_id)
                _schedule_persist_cached_code_state(lesson_id, page_id=page_id, delay=1.0)
            else:
                if "files" not in current:
                    current["files"] = {current.get("file_name", "main.py"): current.get("code", "")}
                if "open_tabs" not in current:
                    current["open_tabs"] = [current.get("file_name", "main.py")]
                if "active_file" not in current:
                    current["active_file"] = current.get("file_name", "main.py")
                if "revision" not in current:
                    current["revision"] = int(current.get("version") or 1)
                _update_cached_code_state(lesson_id, current, page_id=page_id)

            if current:
                socketio.emit("lesson_code_snapshot", {"lesson_id": lesson_id, "page_id": page_id, **current}, room=request.sid, namespace="/lesson")
        except Exception as error:
            logger.warning("lesson_code_join failed: %s", error)

    @socketio.on("lesson_code_patch", namespace="/lesson")
    def _on_lesson_code_patch(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            page_id = str((data or {}).get("page_id") or ((data or {}).get("patch") or {}).get("page_id") or "page_1")
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if identity:
                role = identity.get("role", "student")
            else:
                _lesson, role = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access(lesson_id)
            control = _room_control(lesson_id)
            if role == "parent" or not control.get("code_sync") or (role != "teacher" and (not control.get("student_code_editing") or control.get("freeze_student"))):
                if role == "student" and control.get("freeze_student"):
                    socketio.emit("whiteboard_error", {"message": "Редактирование кода заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                elif role == "student" and not control.get("student_code_editing"):
                    curr_rev = int((_load_cached_code_state(lesson_id, page_id=page_id) or {}).get("revision") or 0)
                    socketio.emit("lesson_code_rejected", {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "file_name": file_name,
                        "op_id": op_id,
                        "reason": "student_code_editing_disabled",
                        "message": "Редактирование кода отключено преподавателем",
                        "revision": curr_rev,
                    }, room=request.sid, namespace="/lesson")
                return

            patch_dict = (data or {}).get("patch") or (data or {}).get("op") or {}
            file_name = str((data or {}).get("file_name") or patch_dict.get("file_name") or "main.py")[:120]
            op_id = str((data or {}).get("op_id") or patch_dict.get("op_id") or f"op_{int(time() * 1000)}")
            client_id = str((data or {}).get("client_id") or patch_dict.get("client_id") or "")
            base_revision = int((data or {}).get("base_revision") or patch_dict.get("base_revision") or 0)
            start = max(0, int(patch_dict.get("start") if "start" in patch_dict else (data or {}).get("start") or 0))
            end = max(start, int(patch_dict.get("end") if "end" in patch_dict else (data or {}).get("end") or start))
            inserted = _canonicalize_lf(str(patch_dict.get("inserted") if "inserted" in patch_dict else (data or {}).get("inserted") or "")[:50000])
            cursor = (data or {}).get("cursor") or patch_dict.get("cursor") or {}

            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode, set_dirty_code, atomic_cas_json
            is_healthy = is_distributed_runtime_healthy()
            if not is_healthy and not is_single_process_mode():
                socketio.emit("lesson_sync_degraded", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "degraded": True,
                    "reason": "distributed_runtime_unavailable",
                    "message": "Распределённая синхронизация временно недоступна. Совместное редактирование ограничено во избежание split-brain.",
                }, room=_room(lesson_id), namespace="/lesson")
                if role != "teacher":
                    curr_rev = int((_load_cached_code_state(lesson_id, page_id=page_id) or {}).get("revision") or 0)
                    socketio.emit("lesson_code_conflict", {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "file_name": file_name,
                        "server_revision": curr_rev,
                        "rejected_base_revision": base_revision,
                        "message": "Синхронизация временно недоступна (сбой брокера сообщений). Совместное редактирование заблокировано во избежание split-brain."
                    }, room=request.sid, namespace="/lesson")
                    return

            def _apply_patch(curr):
                c_dict = dict(curr or {})
                if not c_dict:
                    loaded = _load_cached_code_state(lesson_id, page_id=page_id)
                    c_dict = dict(loaded or {})
                c_rev = int(c_dict.get("revision") or c_dict.get("version") or 0)
                f_dict = dict(c_dict.get("files") or {})
                history = list(c_dict.get("history") or [])
                deleted_files = list(c_dict.get("deleted_files") or [])

                if file_name in deleted_files or (file_name != "main.py" and file_name not in f_dict):
                    return {
                        "file_deleted": True,
                        "file_name": file_name,
                        "revision": c_rev,
                        "deleted_files": deleted_files,
                    }, True

                for past_op in history:
                    if past_op.get("op_id") == op_id:
                        return {
                            "already_applied": True,
                            "revision": past_op.get("revision", c_rev),
                            "file_name": file_name,
                            "op_id": op_id,
                        }, True

                file_text = _canonicalize_lf(str(f_dict.get(file_name) or ""))

                if history:
                    min_history_rev = int(history[0].get("revision") or 0)
                    if base_revision < min_history_rev - 1:
                        return {
                            "resync_required": True,
                            "server_revision": c_rev,
                            "file_name": file_name,
                        }, True

                concurrent_ops = [
                    op for op in history
                    if op.get("file_name") == file_name
                    and int(op.get("revision") or 0) > base_revision
                    and (not client_id or op.get("client_id") != client_id)
                ]

                cur_start = start
                cur_end = end
                cur_inserted = inserted
                for c_op in concurrent_ops:
                    is_tie_breaker = bool(client_id and c_op.get("client_id") and client_id > str(c_op.get("client_id")))
                    transformed = _ot_transform_op(
                        {"start": cur_start, "end": cur_end, "inserted": cur_inserted},
                        c_op,
                        is_tie_breaker=is_tie_breaker,
                    )
                    cur_start = transformed["start"]
                    cur_end = transformed["end"]
                    cur_inserted = transformed["inserted"]

                py_start = _utf16_to_py_offset(file_text, cur_start)
                py_end = _utf16_to_py_offset(file_text, cur_end)
                py_start = min(py_start, len(file_text))
                py_end = min(max(py_start, py_end), len(file_text))

                next_text = file_text[:py_start] + cur_inserted + file_text[py_end:]
                f_dict[file_name] = next_text

                n_rev = c_rev + 1
                tabs = list(c_dict.get("open_tabs") or [file_name])
                if file_name not in tabs:
                    tabs.append(file_name)

                applied_op = {
                    "op_id": op_id,
                    "client_id": client_id,
                    "user_id": current_user.id,
                    "file_name": file_name,
                    "revision": n_rev,
                    "base_revision": base_revision,
                    "start": cur_start,
                    "end": cur_end,
                    "inserted": cur_inserted,
                    "updated_at": int(time() * 1000),
                }
                history.append(applied_op)
                if len(history) > 100:
                    history = history[-100:]

                res_state = {
                    "file_name": file_name,
                    "code": next_text if c_dict.get("active_file", file_name) == file_name else c_dict.get("code", ""),
                    "files": f_dict,
                    "open_tabs": tabs,
                    "active_file": c_dict.get("active_file") or file_name,
                    "deleted_files": deleted_files,
                    "revision": n_rev,
                    "version": n_rev,
                    "history": history,
                    "updated_at": int(time() * 1000),
                    "last_modified_by": current_user.id,
                    "_last_applied_op": applied_op,
                    "_next_text": next_text,
                    "_transformed_start": cur_start,
                    "_transformed_end": cur_end,
                }
                return res_state, False

            cas_res = atomic_cas_json(_code_state_key(lesson_id, page_id=page_id), _apply_patch, ttl_seconds=LESSON_CACHE_TTL)
            if not cas_res or cas_res.get("resync_required"):
                curr_state = _load_cached_code_state(lesson_id, page_id=page_id) or {}
                socketio.emit("lesson_code_snapshot", {"lesson_id": lesson_id, "page_id": page_id, **curr_state}, room=request.sid, namespace="/lesson")
                return

            if cas_res.get("file_deleted"):
                curr_state = _load_cached_code_state(lesson_id, page_id=page_id) or {}
                socketio.emit("lesson_vfs_file_delete", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "user_id": current_user.id,
                    "file_name": file_name,
                    "open_tabs": curr_state.get("open_tabs", ["main.py"]),
                    "active_file": curr_state.get("active_file", "main.py"),
                    "files": curr_state.get("files", {}),
                    "deleted_files": curr_state.get("deleted_files", []),
                    "revision": curr_state.get("revision", 0),
                }, room=request.sid, namespace="/lesson")
                return

            if cas_res.get("already_applied"):
                socketio.emit("lesson_code_ack", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "file_name": file_name,
                    "op_id": op_id,
                    "revision": cas_res.get("revision"),
                    "status": "already_applied",
                }, room=request.sid, namespace="/lesson")
                return

            new_rev = cas_res["revision"]
            next_text = cas_res.get("_next_text", cas_res.get("files", {}).get(file_name, ""))
            trans_start = cas_res.get("_transformed_start", start)
            trans_end = cas_res.get("_transformed_end", end)

            _set_code_state_cache(lesson_id, cas_res, page_id=page_id)
            set_dirty_code(lesson_id, new_rev, author_id=current_user.id)
            _schedule_persist_cached_code_state(lesson_id, page_id=page_id, delay=1.5)

            socketio.emit("lesson_code_patch", {
                "lesson_id": lesson_id,
                "page_id": page_id,
                "file_name": file_name,
                "op_id": op_id,
                "client_id": client_id,
                "user_id": current_user.id,
                "revision": new_rev,
                "base_revision": base_revision,
                "start": trans_start,
                "end": trans_end,
                "inserted": cas_res.get("_last_applied_op", {}).get("inserted", inserted),
                "code_after": next_text,
                "cursor": cursor,
            }, room=_room(lesson_id), namespace="/lesson", include_self=False)

            socketio.emit("lesson_code_ack", {
                "lesson_id": lesson_id,
                "page_id": page_id,
                "file_name": file_name,
                "op_id": op_id,
                "revision": new_rev,
                "status": "synced",
            }, room=request.sid, namespace="/lesson")
        except Exception as error:
            logger.warning("lesson_code_patch failed: %s", error)

    @socketio.on("lesson_code_update", namespace="/lesson")
    def _on_lesson_code_update(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            page_id = str((data or {}).get("page_id") or "page_1")
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if identity:
                role = identity.get("role", "student")
            else:
                _lesson, role = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access(lesson_id)
            control = _room_control(lesson_id)
            if role == "parent" or not control.get("code_sync") or (role != "teacher" and (not control.get("student_code_editing") or control.get("freeze_student"))):
                if role == "student" and control.get("freeze_student"):
                    socketio.emit("whiteboard_error", {"message": "Редактирование кода заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                return
            throttle_key = f"{lesson_id}:{page_id}:{current_user.id}:{request.sid}"
            now = monotonic()
            _lesson_code_update_emit_at[throttle_key] = now
            code = str((data or {}).get("code") or "")[:100000]
            file_name = str((data or {}).get("file_name") or "main.py")[:120]
            base_revision = (data or {}).get("base_revision")

            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode, set_dirty_code, atomic_cas_json
            is_healthy = is_distributed_runtime_healthy()
            if not is_healthy and not is_single_process_mode():
                socketio.emit("lesson_sync_degraded", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "degraded": True,
                    "reason": "distributed_runtime_unavailable",
                    "message": "Распределённая синхронизация временно недоступна. Совместное редактирование ограничено во избежание split-brain.",
                }, room=_room(lesson_id), namespace="/lesson")
                if role != "teacher":
                    curr_rev = int((_load_cached_code_state(lesson_id, page_id=page_id) or {}).get("revision") or 0)
                    socketio.emit("lesson_code_conflict", {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "file_name": file_name,
                        "server_revision": curr_rev,
                        "rejected_base_revision": base_revision,
                        "rejected_code": code,
                        "message": "Синхронизация временно недоступна (сбой брокера сообщений). Совместное редактирование заблокировано во избежание split-brain."
                    }, room=request.sid, namespace="/lesson")
                    return

            force = bool((data or {}).get("force")) and role == "teacher"

            def _apply_code_update(curr):
                c_dict = dict(curr or {})
                c_rev = int(c_dict.get("revision") or c_dict.get("version") or 0)
                f_dict = dict(c_dict.get("files") or {})
                if not force:
                    if base_revision is not None:
                        try:
                            base_int = int(base_revision)
                            if base_int < c_rev:
                                srv_code = f_dict.get(file_name, "")
                                if code != srv_code:
                                    return {"conflict": True, "server_revision": c_rev, "server_code": srv_code, "rejected_base": base_int}, True
                        except (ValueError, TypeError):
                            pass
                    elif c_rev > 0:
                        srv_code = f_dict.get(file_name, "")
                deleted_files = list(c_dict.get("deleted_files") or [])
                if file_name in deleted_files or (file_name != "main.py" and file_name not in f_dict):
                    return {"conflict": False, "deleted": True, "server_revision": c_rev, "deleted_files": deleted_files}, True
                n_rev = c_rev + 1
                f_dict[file_name] = code
                tabs = list(c_dict.get("open_tabs") or [file_name])
                if file_name not in tabs:
                    tabs.append(file_name)
                res_state = {
                    "file_name": file_name,
                    "code": code,
                    "files": f_dict,
                    "open_tabs": tabs,
                    "active_file": file_name,
                    "deleted_files": deleted_files,
                    "revision": n_rev,
                    "version": n_rev,
                    "updated_at": int(time() * 1000),
                    "last_modified_by": current_user.id,
                }
                return res_state, False

            cas_res = atomic_cas_json(_code_state_key(lesson_id, page_id=page_id), _apply_code_update, ttl_seconds=LESSON_CACHE_TTL)
            if cas_res and cas_res.get("deleted"):
                curr_state = _load_cached_code_state(lesson_id, page_id=page_id) or {}
                socketio.emit("lesson_vfs_file_delete", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "user_id": current_user.id,
                    "file_name": file_name,
                    "open_tabs": curr_state.get("open_tabs", ["main.py"]),
                    "active_file": curr_state.get("active_file", "main.py"),
                    "files": curr_state.get("files", {}),
                    "deleted_files": curr_state.get("deleted_files", []),
                    "revision": curr_state.get("revision", 0),
                }, room=request.sid, namespace="/lesson")
                return
            if cas_res and cas_res.get("conflict"):
                socketio.emit("lesson_code_conflict", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "file_name": file_name,
                    "server_revision": cas_res["server_revision"],
                    "rejected_base_revision": cas_res.get("rejected_base"),
                    "server_code": cas_res.get("server_code", ""),
                    "rejected_code": code,
                    "message": "Конфликт версий: файл был изменён другим участником."
                }, room=request.sid, namespace="/lesson")
                return

            if not cas_res:
                curr_state = _load_cached_code_state(lesson_id, page_id=page_id) or {}
                cas_res, abort = _apply_code_update(curr_state)
                if abort and cas_res and cas_res.get("deleted"):
                    socketio.emit("lesson_vfs_file_delete", {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "user_id": current_user.id,
                        "file_name": file_name,
                        "open_tabs": curr_state.get("open_tabs", ["main.py"]),
                        "active_file": curr_state.get("active_file", "main.py"),
                        "files": curr_state.get("files", {}),
                        "deleted_files": curr_state.get("deleted_files", []),
                        "revision": curr_state.get("revision", 0),
                    }, room=request.sid, namespace="/lesson")
                    return
                if abort and cas_res and cas_res.get("conflict"):
                    socketio.emit("lesson_code_conflict", {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "file_name": file_name,
                        "server_revision": cas_res["server_revision"],
                        "rejected_base_revision": cas_res.get("rejected_base"),
                        "server_code": cas_res.get("server_code", ""),
                        "rejected_code": code,
                        "message": "Конфликт версий: файл был изменён другим участником."
                    }, room=request.sid, namespace="/lesson")
                    return

            state = cas_res
            _set_code_state_cache(lesson_id, state, page_id=page_id)
            set_dirty_code(lesson_id, state["revision"], current_user.id)

            ack_status = "degraded" if not is_healthy and not is_single_process_mode() else "synced"
            socketio.emit("lesson_code_ack", {
                "lesson_id": lesson_id,
                "page_id": page_id,
                "file_name": file_name,
                "revision": state["revision"],
                "status": ack_status,
                "durable": False
            }, room=request.sid, namespace="/lesson")

            socketio.emit("lesson_code_update", {
                "lesson_id": lesson_id,
                "page_id": page_id,
                "user_id": current_user.id,
                **state
            }, room=_room(lesson_id), namespace="/lesson", include_self=False)

            _schedule_persist_cached_code_state(lesson_id, page_id=page_id, delay=1.0)
        except Exception as error:
            logger.warning("lesson_code_update failed: %s", error)

    @socketio.on("lesson_vfs_file_create", namespace="/lesson")
    def _on_lesson_vfs_file_create(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if identity:
                role = identity.get("role", "student")
            else:
                _, auth_role = _get_lesson_auth(lesson_id)
                role = auth_role or "student"
            control = _room_control(lesson_id)
            if role == "parent" or not control.get("code_sync") or (role != "teacher" and (not control.get("student_code_editing") or control.get("freeze_student"))):
                if role == "student" and control.get("freeze_student"):
                    socketio.emit("whiteboard_error", {"message": "Редактирование кода заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                return

            file_name = str((data or {}).get("file_name") or "").strip()[:120]
            file_name = file_name.replace("/", "").replace("\\", "").replace("\0", "").strip()
            if not file_name:
                return
            code = str((data or {}).get("code") or "")[:100000]

            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode, set_dirty_code
            is_healthy = is_distributed_runtime_healthy()
            if not is_healthy and not is_single_process_mode():
                socketio.emit("lesson_sync_degraded", {
                    "lesson_id": lesson_id,
                    "degraded": True,
                    "reason": "distributed_runtime_unavailable",
                    "message": "Распределённая синхронизация временно недоступна. Управление файлами ограничено во избежание split-brain.",
                }, room=_room(lesson_id), namespace="/lesson")
                if role != "teacher":
                    curr_rev = int((_load_cached_code_state(lesson_id) or {}).get("revision") or 0)
                    socketio.emit("lesson_code_conflict", {
                        "lesson_id": lesson_id,
                        "file_name": file_name,
                        "server_revision": curr_rev,
                        "reason": "distributed_sync_unavailable",
                        "message": "Синхронизация временно недоступна (сбой брокера сообщений). Создание файлов заблокировано во избежание split-brain."
                    }, room=request.sid, namespace="/lesson")
                    return

            curr_state = _load_cached_code_state(lesson_id) or {}
            files_dict = dict(curr_state.get("files") or {})
            files_dict[file_name] = code
            open_tabs = list(curr_state.get("open_tabs") or [])
            if file_name not in open_tabs:
                open_tabs.append(file_name)

            deleted_files = [f for f in (curr_state.get("deleted_files") or []) if f != file_name]

            new_rev = int(curr_state.get("revision") or curr_state.get("version") or 0) + 1
            state = {
                "file_name": file_name,
                "code": code,
                "files": files_dict,
                "open_tabs": open_tabs,
                "active_file": file_name,
                "deleted_files": deleted_files,
                "revision": new_rev,
                "version": new_rev,
                "updated_at": int(time() * 1000),
                "last_modified_by": current_user.id,
            }
            _update_cached_code_state(lesson_id, state)
            set_dirty_code(lesson_id, new_rev, current_user.id)

            ack_status = "degraded" if not is_healthy and not is_single_process_mode() else "synced"
            socketio.emit("lesson_code_ack", {
                "lesson_id": lesson_id,
                "file_name": file_name,
                "revision": new_rev,
                "status": ack_status,
                "durable": False
            }, room=request.sid, namespace="/lesson")

            socketio.emit("lesson_vfs_file_create", {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "file_name": file_name,
                "code": code,
                "open_tabs": open_tabs,
                "active_file": file_name,
                "files": files_dict,
                "deleted_files": deleted_files,
                "revision": new_rev,
                "is_ack": True,
            }, room=request.sid, namespace="/lesson")

            socketio.emit("lesson_vfs_file_create", {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "file_name": file_name,
                "code": code,
                "open_tabs": open_tabs,
                "active_file": file_name,
                "files": files_dict,
                "deleted_files": deleted_files,
                "revision": new_rev,
                "is_ack": False,
            }, room=_room(lesson_id), namespace="/lesson", include_self=False)

            _schedule_persist_cached_code_state(lesson_id, delay=0.1)
        except Exception as error:
            logger.warning("lesson_vfs_file_create failed: %s", error)

    @socketio.on("lesson_vfs_file_rename", namespace="/lesson")
    def _on_lesson_vfs_file_rename(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            role = identity.get("role", "student") if identity else "student"
            control = _room_control(lesson_id)
            if role == "parent" or not control.get("code_sync") or (role != "teacher" and (not control.get("student_code_editing") or control.get("freeze_student"))):
                if role == "student" and control.get("freeze_student"):
                    socketio.emit("whiteboard_error", {"message": "Редактирование кода заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                return

            old_name = str((data or {}).get("old_name") or "").strip()[:120]
            new_name = str((data or {}).get("new_name") or "").strip()[:120]
            new_name = new_name.replace("/", "").replace("\\", "").replace("\0", "").strip()
            if not old_name or not new_name or old_name == new_name or old_name == "main.py":
                return

            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode, set_dirty_code
            is_healthy = is_distributed_runtime_healthy()
            if not is_healthy and not is_single_process_mode():
                socketio.emit("lesson_sync_degraded", {
                    "lesson_id": lesson_id,
                    "degraded": True,
                    "reason": "distributed_runtime_unavailable",
                    "message": "Распределённая синхронизация временно недоступна. Управление файлами ограничено во избежание split-brain.",
                }, room=_room(lesson_id), namespace="/lesson")
                if role != "teacher":
                    curr_rev = int((_load_cached_code_state(lesson_id) or {}).get("revision") or 0)
                    socketio.emit("lesson_code_conflict", {
                        "lesson_id": lesson_id,
                        "file_name": new_name,
                        "server_revision": curr_rev,
                        "reason": "distributed_sync_unavailable",
                        "message": "Синхронизация временно недоступна (сбой брокера сообщений). Переименование файлов заблокировано во избежание split-brain."
                    }, room=request.sid, namespace="/lesson")
                    return

            curr_state = _load_cached_code_state(lesson_id) or {}
            files_dict = dict(curr_state.get("files") or {})
            if old_name not in files_dict:
                if curr_state.get("file_name") == old_name and curr_state.get("code") is not None:
                    files_dict[old_name] = str(curr_state.get("code") or "")
                elif (data or {}).get("code") is not None:
                    files_dict[old_name] = str((data or {}).get("code") or "")
                else:
                    return
            code = files_dict.pop(old_name, str((data or {}).get("code") or ""))
            files_dict[new_name] = code
            open_tabs = [new_name if t == old_name else t for t in (curr_state.get("open_tabs") or [])]
            active_file = new_name if curr_state.get("active_file") == old_name else curr_state.get("active_file", new_name)

            new_rev = int(curr_state.get("revision") or curr_state.get("version") or 0) + 1
            state = {
                "file_name": active_file,
                "code": files_dict.get(active_file, ""),
                "files": files_dict,
                "open_tabs": open_tabs,
                "active_file": active_file,
                "revision": new_rev,
                "version": new_rev,
                "updated_at": int(time() * 1000),
                "last_modified_by": current_user.id,
            }
            _update_cached_code_state(lesson_id, state)
            set_dirty_code(lesson_id, new_rev, current_user.id)

            ack_status = "degraded" if not is_healthy and not is_single_process_mode() else "synced"
            socketio.emit("lesson_code_ack", {
                "lesson_id": lesson_id,
                "file_name": new_name,
                "revision": new_rev,
                "status": ack_status,
                "durable": False
            }, room=request.sid, namespace="/lesson")

            socketio.emit("lesson_vfs_file_rename", {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "old_name": old_name,
                "new_name": new_name,
                "open_tabs": open_tabs,
                "active_file": active_file,
                "files": files_dict,
                "revision": new_rev,
            }, room=_room(lesson_id), namespace="/lesson", include_self=False)

            _schedule_persist_cached_code_state(lesson_id, delay=0.1)
        except Exception as error:
            logger.warning("lesson_vfs_file_rename failed: %s", error)

    @socketio.on("lesson_vfs_file_delete", namespace="/lesson")
    def _on_lesson_vfs_file_delete(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if identity:
                role = identity.get("role", "student")
            else:
                _, auth_role = _get_lesson_auth(lesson_id)
                role = auth_role or "student"
            control = _room_control(lesson_id)
            if role == "parent" or not control.get("code_sync") or (role != "teacher" and (not control.get("student_code_editing") or control.get("freeze_student"))):
                if role == "student" and control.get("freeze_student"):
                    socketio.emit("whiteboard_error", {"message": "Редактирование кода заблокировано преподавателем"}, room=request.sid, namespace="/lesson")
                return

            file_name = str((data or {}).get("file_name") or "").strip()[:120]
            if not file_name or file_name == "main.py":
                return

            from app.runtime_state import is_distributed_runtime_healthy, is_single_process_mode, set_dirty_code
            is_healthy = is_distributed_runtime_healthy()
            if not is_healthy and not is_single_process_mode():
                socketio.emit("lesson_sync_degraded", {
                    "lesson_id": lesson_id,
                    "degraded": True,
                    "reason": "distributed_runtime_unavailable",
                    "message": "Распределённая синхронизация временно недоступна. Управление файлами ограничено во избежание split-brain.",
                }, room=_room(lesson_id), namespace="/lesson")
                if role != "teacher":
                    curr_rev = int((_load_cached_code_state(lesson_id) or {}).get("revision") or 0)
                    socketio.emit("lesson_code_conflict", {
                        "lesson_id": lesson_id,
                        "file_name": file_name,
                        "server_revision": curr_rev,
                        "reason": "distributed_sync_unavailable",
                        "message": "Синхронизация временно недоступна (сбой брокера сообщений). Удаление файлов заблокировано во избежание split-brain."
                    }, room=request.sid, namespace="/lesson")
                    return

            curr_state = _load_cached_code_state(lesson_id) or {}
            files_dict = dict(curr_state.get("files") or {})
            files_dict.pop(file_name, None)
            open_tabs = [t for t in (curr_state.get("open_tabs") or []) if t != file_name]
            if not open_tabs:
                open_tabs = ["main.py"]
            active_file = curr_state.get("active_file")
            if active_file == file_name:
                active_file = open_tabs[0]

            deleted_files = list(curr_state.get("deleted_files") or [])
            if file_name not in deleted_files:
                deleted_files.append(file_name)

            new_rev = int(curr_state.get("revision") or curr_state.get("version") or 0) + 1
            state = {
                "file_name": active_file,
                "code": files_dict.get(active_file, ""),
                "files": files_dict,
                "open_tabs": open_tabs,
                "active_file": active_file,
                "deleted_files": deleted_files,
                "revision": new_rev,
                "version": new_rev,
                "updated_at": int(time() * 1000),
                "last_modified_by": current_user.id,
            }
            _update_cached_code_state(lesson_id, state)
            set_dirty_code(lesson_id, new_rev, current_user.id)

            ack_status = "degraded" if not is_healthy and not is_single_process_mode() else "synced"
            socketio.emit("lesson_code_ack", {
                "lesson_id": lesson_id,
                "file_name": file_name,
                "revision": new_rev,
                "status": ack_status,
                "durable": False
            }, room=request.sid, namespace="/lesson")

            socketio.emit("lesson_vfs_file_delete", {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "file_name": file_name,
                "open_tabs": open_tabs,
                "active_file": active_file,
                "files": files_dict,
                "deleted_files": deleted_files,
                "revision": new_rev,
                "is_ack": True,
            }, room=request.sid, namespace="/lesson")

            socketio.emit("lesson_vfs_file_delete", {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "file_name": file_name,
                "open_tabs": open_tabs,
                "active_file": active_file,
                "files": files_dict,
                "deleted_files": deleted_files,
                "revision": new_rev,
                "is_ack": False,
            }, room=_room(lesson_id), namespace="/lesson", include_self=False)

            _schedule_persist_cached_code_state(lesson_id, delay=0.1)
        except Exception as error:
            logger.warning("lesson_vfs_file_delete failed: %s", error)

    @socketio.on("lesson_vfs_tab_switch", namespace="/lesson")
    def _on_lesson_vfs_tab_switch(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            control = _room_control(lesson_id)
            if not control.get("code_sync"):
                return

            file_name = str((data or {}).get("file_name") or "main.py")[:120]
            curr_state = _load_cached_code_state(lesson_id) or {}
            files_dict = dict(curr_state.get("files") or {})
            deleted_files = list(curr_state.get("deleted_files") or [])
            if file_name != "main.py" and (file_name not in files_dict or file_name in deleted_files):
                if file_name in deleted_files:
                    active_fallback = "main.py"
                    curr_state["active_file"] = active_fallback
                    _update_cached_code_state(lesson_id, curr_state)
                    socketio.emit("lesson_vfs_tab_switch", {
                        "lesson_id": lesson_id,
                        "user_id": current_user.id,
                        "file_name": active_fallback,
                        "open_tabs": curr_state.get("open_tabs", ["main.py"]),
                        "active_file": active_fallback,
                        "revision": curr_state.get("revision", 0),
                    }, room=request.sid, namespace="/lesson")
                return
            curr_state["active_file"] = file_name
            curr_state["file_name"] = file_name
            open_tabs = list(curr_state.get("open_tabs") or [])
            if file_name not in open_tabs:
                open_tabs.append(file_name)
                curr_state["open_tabs"] = open_tabs

            _update_cached_code_state(lesson_id, curr_state)

            socketio.emit("lesson_vfs_tab_switch", {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "file_name": file_name,
                "open_tabs": open_tabs,
            }, room=_room(lesson_id), namespace="/lesson", include_self=False)
        except Exception as error:
            logger.warning("lesson_vfs_tab_switch failed: %s", error)

    @socketio.on("presence_heartbeat", namespace="/lesson")
    def _on_presence_heartbeat(data):
        try:
            _sync_socket_user()
            if not current_user.is_authenticated:
                return
            from app.runtime_state import refresh_connection_lease
            refresh_connection_lease(request.sid)
            lesson_id = (data or {}).get("lesson_id")
            if lesson_id:
                try:
                    lid = int(lesson_id)
                    presence_list, modified = _prune_stale_connections_with_status(lid)
                    if modified:
                        socketio.emit(
                            "lesson_presence",
                            _presence_payload(lid, presence_list),
                            room=_room(lid),
                            namespace="/lesson",
                        )
                except Exception:
                    pass
        finally:
            _release_socket_db_session()

    @socketio.on("lesson_sync_ping", namespace="/lesson")
    def _on_lesson_sync_ping(data):
        try:
            _sync_socket_user()
            if not current_user.is_authenticated:
                return
            try:
                lesson_id = int((data or {}).get("lesson_id") or 0)
                if not lesson_id:
                    return
                if not _get_lesson_auth(lesson_id)[1]:
                    return
                from app.runtime_state import refresh_connection_lease
                refresh_connection_lease(request.sid)
                page_id = str((data or {}).get("page_id") or "page_1")[:64]
                state = _load_cached_code_state(lesson_id, page_id=page_id) or {}
                rev = int(state.get("revision") or state.get("version") or 0)
                active_page = _load_cached_board_active_page(lesson_id)
                _release_socket_db_session()
                socketio.emit("lesson_sync_pong", {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "revision": rev,
                    "active_page_id": active_page,
                }, room=request.sid, namespace="/lesson")
            except Exception as error:
                logger.warning("lesson_sync_ping failed: %s", error)
        finally:
            _release_socket_db_session()

    @socketio.on("lesson_code_resync", namespace="/lesson")
    def _on_lesson_code_resync(data):
        try:
            _sync_socket_user()
            if not current_user.is_authenticated:
                return
            try:
                lesson_id = int((data or {}).get("lesson_id") or 0)
                if not lesson_id:
                    return
                if not _get_lesson_auth(lesson_id)[1]:
                    return
                page_id = str((data or {}).get("page_id") or "page_1")[:64]
                current = _load_cached_code_state(lesson_id, page_id=page_id)
                _release_socket_db_session()
                if current:
                    socketio.emit("lesson_code_snapshot", {"lesson_id": lesson_id, "page_id": page_id, **current}, room=request.sid, namespace="/lesson")
            except Exception as error:
                logger.warning("lesson_code_resync failed: %s", error)
        finally:
            _release_socket_db_session()

    @socketio.on("lesson_code_cursor", namespace="/lesson")
    def _on_lesson_code_cursor(data):
        """Ephemeral code cursor/selection relay (0 SQL queries)."""
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            page_id = str((data or {}).get("page_id") or "page_1")[:64]
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if not identity:
                return
            throttle_key = f"{lesson_id}:{page_id}:{current_user.id}:{request.sid}"
            now = monotonic()
            is_final_or_hidden = bool((data or {}).get("final")) or bool((data or {}).get("hidden"))
            if not is_final_or_hidden and now - _lesson_code_cursor_emit_at.get(throttle_key, 0.0) < 0.020:
                return
            _lesson_code_cursor_emit_at[throttle_key] = now
            control = _room_control(lesson_id)
            if control.get("cursor_sync") is False or control.get("code_sync") is False:
                return
            raw_anchor = (data or {}).get("anchor")
            raw_head = (data or {}).get("head")
            if raw_anchor is None:
                raw_anchor = (data or {}).get("start", 0)
            if raw_head is None:
                raw_head = (data or {}).get("end", raw_anchor)
            anchor = int(raw_anchor)
            head = int(raw_head)
            is_hidden = bool((data or {}).get("hidden")) or anchor < 0 or head < 0
            safe_anchor = -1 if is_hidden else max(0, min(anchor, 500_000))
            safe_head = -1 if is_hidden else max(0, min(head, 500_000))
            start_pos = -1 if is_hidden else min(safe_anchor, safe_head)
            end_pos = -1 if is_hidden else max(safe_anchor, safe_head)
            socketio.emit(
                "lesson_code_cursor",
                {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "user_id": current_user.id,
                    "name": identity.get("name") or getattr(current_user, "username", None) or "Участник",
                    "role": identity.get("role") or "student",
                    "color": identity.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)],
                    "file_name": str((data or {}).get("file_name") or "main.py")[:120],
                    "hidden": is_hidden,
                    "anchor": safe_anchor,
                    "head": safe_head,
                    "start": start_pos,
                    "end": end_pos,
                    "cursor": {
                        "start": start_pos,
                        "end": end_pos,
                    },
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
        except Exception:
            return

    @socketio.on("lesson_code_line_ping", namespace="/lesson")
    def _on_lesson_code_line_ping(data):
        """Ephemeral code line pointer ping relay (0 SQL queries)."""
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            page_id = str((data or {}).get("page_id") or "page_1")[:64]
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if not identity:
                return
            throttle_key = f"{lesson_id}:{current_user.id}:{request.sid}"
            now = monotonic()
            if now - _lesson_code_line_ping_emit_at.get(throttle_key, 0.0) < 0.150:
                return
            _lesson_code_line_ping_emit_at[throttle_key] = now
            control = _room_control(lesson_id)
            if control.get("code_sync") is False:
                return
            line_num = max(1, min(int((data or {}).get("line", 1)), 50_000))
            socketio.emit(
                "lesson_code_line_ping",
                {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "file_name": str((data or {}).get("file_name") or "main.py")[:120],
                    "line": line_num,
                    "user_id": current_user.id,
                    "name": identity.get("name") or getattr(current_user, "username", None) or "Участник",
                    "role": identity.get("role") or "student",
                    "color": identity.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)],
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
        except Exception:
            return

    @socketio.on("whiteboard_operation", namespace="/lesson")
    def _on_whiteboard_operation(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            from flask_socketio import join_room
            join_room(_room(lesson_id))
            from app.lessons.routes import _whiteboard_access
            _lesson, role = _whiteboard_access(lesson_id)
            if role == "parent":
                socketio.emit("whiteboard_error", {"message": "Недостаточно прав для изменения доски"}, room=request.sid, namespace="/lesson")
                return
            from app.lessons.whiteboard_service import (
                WhiteboardConflict,
                WhiteboardOperationError,
                get_or_create_board,
                persist_operations,
            )
            board = get_or_create_board(lesson_id)
            operation = dict((data or {}).get("operation") or {})
            operation.setdefault("operation_id", uuid4().hex)
            if role != "teacher":
                control = _room_control(lesson_id)
                if control.get("freeze_student") or control.get("board_locked"):
                    socketio.emit("whiteboard_error", {"message": "Операции на доске заблокированы преподавателем"}, room=request.sid, namespace="/lesson")
                    return
                if operation.get("type") in {"object.lock", "presentation.update"}:
                    socketio.emit("whiteboard_error", {"message": "Эта операция доступна только преподавателю"}, room=request.sid, namespace="/lesson")
                    return
            operation_lock = _lesson_operation_locks.setdefault(lesson_id, RLock())
            with operation_lock:
                result, accepted = persist_operations(
                    board,
                    [operation],
                    current_user.id,
                    (data or {}).get("client_id"),
                    (data or {}).get("base_version"),
                    role,
                )
            socketio.emit(
                "whiteboard_ack",
                {"lesson_id": lesson_id, "operation_id": operation["operation_id"], "version": result["version"]},
                room=request.sid,
                namespace="/lesson",
            )
            socketio.emit(
                "whiteboard_operations",
                {
                    "lesson_id": lesson_id,
                    "client_id": (data or {}).get("client_id"),
                    "version": result["version"],
                    "operations": [operation] if accepted else [],
                },
                room=f"lesson:{lesson_id}",
                namespace="/lesson",
                include_self=False,
            )
            if operation.get("type") in {"control.update", "presentation.update"}:
                if operation.get("type") == "control.update":
                    _lesson_control_cache[lesson_id] = (
                        monotonic(),
                        result["document"].get("presentation", {}).get("control", {}),
                    )
                socketio.emit(
                    "whiteboard_control",
                    {
                        "lesson_id": lesson_id,
                        "presentation": result["document"].get("presentation", {}),
                    },
                    room=f"lesson:{lesson_id}",
                    namespace="/lesson",
                    include_self=False,
                )
        except WhiteboardConflict as conflict:
            socketio.emit(
                "whiteboard_conflict",
                {"lesson_id": lesson_id, "version": conflict.version, "document": conflict.document},
                room=request.sid,
                namespace="/lesson",
            )
        except Exception as error:
            logger.warning("whiteboard_operation failed: %s", error)
            socketio.emit("whiteboard_error", {"message": str(error), "operation_id": operation.get("operation_id")}, room=request.sid, namespace="/lesson")

    @socketio.on("whiteboard_pointer", namespace="/lesson")
    def _on_whiteboard_pointer(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            throttle_key = f"{lesson_id}:{current_user.id}:{request.sid}"
            now = monotonic()
            if now - _lesson_pointer_emit_at.get(throttle_key, 0.0) < 0.016:
                return
            _lesson_pointer_emit_at[throttle_key] = now
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
            if not identity:
                from app.lessons.routes import _whiteboard_access
                _whiteboard_access(lesson_id)
            if _room_control(lesson_id).get("cursor_sync") is False:
                return
        except Exception:
            return
        identity = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
        socketio.emit(
            "whiteboard_pointer",
            {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "name": identity.get("name") or getattr(current_user, "username", None) or "Участник",
                "color": identity.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)],
                "page_id": (data or {}).get("page_id"),
                "pointer": (data or {}).get("pointer") or {},
            },
            room=f"lesson:{lesson_id}",
            namespace="/lesson",
            include_self=False,
        )

    @socketio.on("whiteboard_presence_update", namespace="/lesson")
    def _on_whiteboard_presence_update(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            _whiteboard_access = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access
            _whiteboard_access(lesson_id)
        except Exception:
            return
        identity = _lesson_presence.setdefault(lesson_id, {}).setdefault(current_user.id, {})
        identity.update({
            "page_id": (data or {}).get("page_id"),
            "follow": bool((data or {}).get("follow")),
        })
        socketio.emit(
            "lesson_presence",
            _presence_payload(lesson_id, list(_lesson_presence[lesson_id].values())),
            room=_room(lesson_id),
            namespace="/lesson",
        )

    if socketio.async_mode == "eventlet":
        from eventlet.semaphore import Semaphore

        _live_stroke_serializers = tuple(Semaphore(1) for _ in range(256))
    elif socketio.async_mode == "gevent":
        from gevent.lock import Semaphore

        _live_stroke_serializers = tuple(Semaphore(1) for _ in range(256))
    else:
        _live_stroke_serializers = tuple(RLock() for _ in range(256))

    def _live_stroke_serializer(lesson_id, stroke_id):
        return _live_stroke_serializers[hash((lesson_id, stroke_id)) % len(_live_stroke_serializers)]

    @socketio.on("whiteboard_live_stroke", namespace="/lesson")
    def _on_whiteboard_live_stroke(data):
        payload = data if isinstance(data, dict) else {}
        try:
            lesson_id = int(payload.get("lesson_id"))
            stroke_id = str(payload.get("stroke_id") or "")[:96]
        except (TypeError, ValueError):
            return _process_whiteboard_live_stroke(data)
        try:
            if not stroke_id:
                return _process_whiteboard_live_stroke(data)
            with _live_stroke_serializer(lesson_id, stroke_id):
                return _process_whiteboard_live_stroke(data)
        finally:
            try:
                from core.db_models import db as _db
                _db.session.remove()
            except Exception:
                pass

    def _process_whiteboard_live_stroke(data):
        from os import environ

        diagnostics_enabled = environ.get("A05_SOCKET_DIAGNOSTICS") == "1"
        handler_started_at = monotonic() if diagnostics_enabled else 0.0
        diagnostic_stages = {}
        diagnostic_stage_started_at = handler_started_at

        def mark_diagnostic_stage(name):
            nonlocal diagnostic_stage_started_at
            if diagnostics_enabled:
                now = monotonic()
                diagnostic_stages[name] = (now - diagnostic_stage_started_at) * 1000
                diagnostic_stage_started_at = now

        _sync_socket_user()
        mark_diagnostic_stage("socket_user")
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            phase = str(payload.get("phase") or payload.get("action") or "")
            if phase not in {"start", "move", "end", "cancel"}:
                raise WhiteboardOperationError("Некорректная фаза live-штриха")
            stroke_id = str(payload.get("stroke_id") or "")[:96]
            if not stroke_id:
                raise WhiteboardOperationError("Live-штрих не содержит идентификатор")
            page_id = str(payload.get("page_id") or "")[:96]
            page_id_default_used = not bool(page_id)
            page_id_default_started_at = monotonic() if diagnostics_enabled else 0.0
            if page_id_default_used:
                try:
                    page_id = _load_cached_board_active_page(lesson_id)
                except Exception:
                    page_id = "page_1"
            page_id_default_ms = (monotonic() - page_id_default_started_at) * 1000 if diagnostics_enabled else 0.0
            mark_diagnostic_stage("payload_and_page_default")
            key = f"{current_user.id}:{stroke_id}"
            terminal_key = (lesson_id, key)
            now = monotonic()
            with _live_strokes_lock:
                for completed_key, expires_at in list(_live_stroke_terminals.items()):
                    if now >= expires_at:
                        _live_stroke_terminals.pop(completed_key, None)
                if terminal_key in _live_stroke_terminals:
                    return
                for active_lesson_id, active_strokes in list(_live_strokes.items()):
                    for active_key, active in list(active_strokes.items()):
                        if now - float(active.get("last_seen") or 0) > _LIVE_STROKE_TTL_SECONDS:
                            active_strokes.pop(active_key, None)
                    if not active_strokes:
                        _live_strokes.pop(active_lesson_id, None)
                lesson_strokes = _live_strokes.setdefault(lesson_id, {})
                existing = lesson_strokes.get(key)
                session_rebind = bool(existing and existing.get("sid") != request.sid)
                if session_rebind and (
                    phase != "start" or existing.get("user_id") != current_user.id
                ):
                    raise WhiteboardOperationError("Live-штрих уже принадлежит другой сессии")
                if phase == "move" and existing is None:
                    return
                if existing is not None:
                    existing_page_id = str(existing.get("page_id") or page_id)
                    if page_id and existing_page_id and page_id != existing_page_id:
                        raise WhiteboardOperationError("Live-штрих нельзя переносить между страницами")
                    page_id = existing_page_id or page_id
            status_check_started_at = monotonic() if diagnostics_enabled else 0.0
            if phase in {"start", "end"} and _lesson_is_completed(lesson_id):
                if existing is not None:
                    with _live_strokes_lock:
                        _live_strokes.get(lesson_id, {}).pop(key, None)
                socketio.emit(
                    "whiteboard_error",
                    {"lesson_id": lesson_id, "message": "Урок завершён: доска доступна только для просмотра"},
                    room=request.sid,
                    namespace="/lesson",
                )
                return
            if diagnostics_enabled:
                diagnostic_stages["lesson_status_ms"] = (monotonic() - status_check_started_at) * 1000
            page_check_started_at = monotonic() if diagnostics_enabled else 0.0
            if phase in {"start", "end"} and page_id not in _load_board_page_ids(lesson_id):
                if existing is not None:
                    with _live_strokes_lock:
                        _live_strokes.get(lesson_id, {}).pop(key, None)
                raise WhiteboardOperationError("Страница доски больше не существует")
            if diagnostics_enabled:
                diagnostic_stages["page_validation_ms"] = (monotonic() - page_check_started_at) * 1000
            fast_path = existing is not None and not session_rebind
            room_control_started_at = monotonic() if diagnostics_enabled else 0.0
            if session_rebind:
                _lesson, role = _whiteboard_access(lesson_id)
                if role == "parent":
                    raise WhiteboardOperationError("Родитель не может рисовать на доске")
                control = _room_control(lesson_id)
                if control.get("live_strokes") is False:
                    return
                _validate_live_stroke_permissions(control, page_id, role)
            elif not fast_path:
                role = (_lesson_presence.get(lesson_id, {}).get(current_user.id) or {}).get("role")
                if not role:
                    _lesson, role = _whiteboard_access(lesson_id)
                if role == "parent":
                    raise WhiteboardOperationError("Родитель не может рисовать на доске")
                control = _room_control(lesson_id)
                if control.get("live_strokes") is False:
                    return
                _validate_live_stroke_permissions(control, page_id, role)
            else:
                role = existing.get("role", "student")
                if phase == "end" and _room_control(lesson_id).get("live_strokes") is False:
                    return
            if diagnostics_enabled:
                diagnostic_stages["room_control_and_access_ms"] = (monotonic() - room_control_started_at) * 1000
            mark_diagnostic_stage("preparation_before_point_sanitization")
            raw_points = payload.get("points")
            if isinstance(raw_points, list):
                points = raw_points
            elif isinstance(payload.get("point"), dict):
                points = [payload.get("point")]
            else:
                points = []
            if len(points) > _LIVE_STROKE_MAX_POINTS_PER_PACKET:
                raise WhiteboardOperationError("Live-пакет содержит слишком много точек")
            def _sanitize_live_point(point):
                if not isinstance(point, dict):
                    return None
                try:
                    x, y = float(point.get("x")), float(point.get("y"))
                except (TypeError, ValueError):
                    return None
                if not (math.isfinite(x) and math.isfinite(y) and abs(x) <= 100000 and abs(y) <= 100000):
                    return None
                out = {"x": x, "y": y}
                raw_p = point.get("p")
                if raw_p is not None and not isinstance(raw_p, bool):
                    try:
                        p_val = float(raw_p)
                        if math.isfinite(p_val) and 0.0 <= p_val <= 1.0:
                            out["p"] = round(p_val, 2)
                    except (TypeError, ValueError):
                        pass
                return out

            safe_points = []
            for point in points:
                cleaned = _sanitize_live_point(point)
                if cleaned is not None:
                    safe_points.append(cleaned)
            raw_stroke = payload.get("stroke") if isinstance(payload.get("stroke"), dict) else {}
            raw_tail_points = payload.get("tail_points") if phase == "end" and isinstance(payload.get("tail_points"), list) else None
            safe_tail_points: list[dict[str, float]] = []
            if raw_tail_points is not None:
                for point in raw_tail_points[:16]:
                    cleaned = _sanitize_live_point(point)
                    if cleaned is not None:
                        safe_tail_points.append(cleaned)
            is_light_end = (phase == "end" and not isinstance(raw_stroke.get("points"), list) and (raw_tail_points is not None or not raw_stroke))
            safe_final_points = None
            final_raw_points = raw_stroke.get("points") if phase == "end" else None
            if isinstance(final_raw_points, list):
                if len(final_raw_points) > _LIVE_STROKE_MAX_POINTS:
                    raise WhiteboardOperationError("Live-штрих слишком длинный")
                safe_final_points = []
                for point in final_raw_points:
                    cleaned = _sanitize_live_point(point)
                    if cleaned is not None:
                        safe_final_points.append(cleaned)
            if fast_path:
                style = existing["style"]
                page_id = existing["page_id"]
            else:
                style_payload = payload.get("style") if isinstance(payload.get("style"), dict) else {}
                try:
                    size_value = float(style_payload.get("size") or payload.get("width") or 4)
                    opacity_value = style_payload.get("opacity")
                    opacity_number = float(1 if opacity_value is None else opacity_value)
                except (TypeError, ValueError):
                    raise WhiteboardOperationError("Некорректный стиль live-штриха")
                if not math.isfinite(size_value) or not math.isfinite(opacity_number):
                    raise WhiteboardOperationError("Некорректный стиль live-штриха")
                style = {
                    "color": str(style_payload.get("color") or payload.get("color") or "#4f46e5")[:32],
                    "size": min(48, max(1, size_value)),
                    "opacity": min(1, max(.1, opacity_number)),
                    "eraser": bool(style_payload.get("eraser")),
                }
                live_type = str(style_payload.get("type") or "")
                if live_type in {"shape", "connector"}:
                    style["type"] = live_type
                    live_shape = str(style_payload.get("shape") or "").strip().lower()
                    if live_shape and len(live_shape) <= 24 and all(char.isalnum() or char == "-" for char in live_shape):
                        style["shape"] = live_shape
            try:
                sequence = int(payload.get("seq") or 0)
            except (TypeError, ValueError):
                sequence = 0
            requested_layer = payload.get("layer") or raw_stroke.get("layer")
            layer = existing.get("layer") if existing else (
                "teacher" if requested_layer == "teacher" and role == "teacher" else "student"
            )
            frame_id = str(payload.get("frame_id") or "")[:96] or None
            with _live_strokes_lock:
                if terminal_key in _live_stroke_terminals:
                    return
                lesson_strokes = _live_strokes.setdefault(lesson_id, {})
                existing = lesson_strokes.get(key)
                if existing and existing.get("sid") != request.sid and (
                    phase != "start" or existing.get("user_id") != current_user.id
                ):
                    raise WhiteboardOperationError("Live-штрих уже принадлежит другой сессии")
                if phase == "move" and existing is None:
                    return
                if existing and sequence > 0 and sequence <= existing.get("seq", 0):
                    return
                if phase == "start" or not existing:
                    if not existing:
                        if len(lesson_strokes) >= _LIVE_STROKE_MAX_PER_LESSON:
                            raise WhiteboardOperationError("Слишком много одновременных штрихов в уроке")
                        if sum(len(active) for active in _live_strokes.values()) >= _LIVE_STROKE_MAX_TOTAL:
                            raise WhiteboardOperationError("Слишком много одновременных live-штрихов")
                    existing = {
                        "user_id": current_user.id,
                        "sid": request.sid,
                        "role": role,
                        "seq": max(0, sequence),
                        "points": [],
                        "style": style,
                        "page_id": page_id,
                        "frame_id": frame_id,
                        "layer": layer,
                        "last_seen": now,
                    }
                    lesson_strokes[key] = existing
                else:
                    existing["seq"] = sequence if sequence > 0 else (existing.get("seq", 0) + 1)
                existing["last_seen"] = now
                if safe_final_points is not None:
                    existing["points"] = safe_final_points
                elif is_light_end and safe_tail_points:
                    existing["points"].extend(safe_tail_points)
                elif phase != "cancel":
                    existing["points"].extend(safe_points)
                if len(existing["points"]) > _LIVE_STROKE_MAX_POINTS:
                    lesson_strokes.pop(key, None)
                    if not lesson_strokes:
                        _live_strokes.pop(lesson_id, None)
                    raise WhiteboardOperationError("Live-штрих слишком длинный")
                all_active_points = sum(
                    len(active.get("points") or [])
                    for active_strokes in _live_strokes.values()
                    for active in active_strokes.values()
                )
                if all_active_points > _LIVE_STROKE_MAX_TOTAL_POINTS:
                    lesson_strokes.pop(key, None)
                    if not lesson_strokes:
                        _live_strokes.pop(lesson_id, None)
                    raise WhiteboardOperationError("Превышен лимит точек активных live-штрихов")
                if phase in {"end", "cancel"}:
                    _live_stroke_terminals[terminal_key] = now + _LIVE_STROKE_TTL_SECONDS
                    lesson_strokes.pop(key, None)
                    if not lesson_strokes:
                        _live_strokes.pop(lesson_id, None)
            profile = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
            final_stroke = None
            if phase == "end" and not is_light_end and existing.get("points"):
                final_stroke = {
                    "id": stroke_id,
                    "page_id": page_id,
                    "layer": layer,
                    "userId": current_user.id,
                    "points": list(existing["points"]),
                    "color": style["color"],
                    "size": style["size"],
                    "width": style["size"],
                    "opacity": style["opacity"],
                    "eraser": style["eraser"],
                    "tool": "eraser" if style["eraser"] else str(raw_stroke.get("tool") or "pen")[:24],
                }
                for field in ("type", "brush", "shape"):
                    if isinstance(raw_stroke.get(field), str):
                        final_stroke[field] = raw_stroke[field][:24]
                if frame_id:
                    final_stroke["frame_id"] = frame_id
            outgoing = {
                "lesson_id": lesson_id,
                "stroke_id": stroke_id,
                "page_id": page_id,
                "frame_id": frame_id,
                "phase": phase,
                "action": phase,
                "seq": existing.get("seq", sequence),
                "points": safe_points,
                "style": style,
                "stroke": final_stroke,
                "layer": layer,
                "user_id": current_user.id,
                "name": profile.get("name") or getattr(current_user, "username", None) or "Участник",
                "color": profile.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)],
            }
            if is_light_end:
                outgoing["tail_points"] = safe_tail_points
            raw_start_index = payload.get("start_index")
            if raw_start_index is not None:
                try:
                    outgoing["start_index"] = max(0, int(raw_start_index))
                except (TypeError, ValueError):
                    pass
            target_room = _teacher_room(lesson_id) if layer == "teacher" else _room(lesson_id)
            mark_diagnostic_stage("stroke_assembly")
            relay_started_at = monotonic() if diagnostics_enabled else 0.0
            # Live packets are previews. Durable writes use board_stroke or whiteboard_operations.
            socketio.emit("whiteboard_live_stroke", outgoing, room=target_room, namespace="/lesson", include_self=False)
            relay_returned_at = monotonic() if diagnostics_enabled else 0.0
            if diagnostics_enabled:
                logger.info(
                    "R-A05 live handler lesson=%s stroke=%s phase=%s seq=%s prep_ms=%.2f emit_ms=%.2f total_ms=%.2f page_default_used=%s page_default_ms=%.2f stages=%s",
                    lesson_id,
                    stroke_id,
                    phase,
                    existing.get("seq", sequence),
                    max(0.0, (relay_started_at - handler_started_at) * 1000),
                    max(0.0, (relay_returned_at - relay_started_at) * 1000),
                    max(0.0, (monotonic() - handler_started_at) * 1000),
                    page_id_default_used,
                    page_id_default_ms,
                    {key: round(value, 2) for key, value in diagnostic_stages.items()},
                )
        except Exception as error:
            socketio.emit("whiteboard_error", {"message": str(error)}, room=request.sid, namespace="/lesson")

    @socketio.on("whiteboard_live_laser", namespace="/lesson")
    def _on_whiteboard_live_laser(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            throttle_key = f"{lesson_id}:{current_user.id}:{request.sid}"
            now = monotonic()
            if now - _lesson_laser_emit_at.get(throttle_key, 0.0) < 0.016:
                return
            _lesson_laser_emit_at[throttle_key] = now
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
            if identity:
                role = identity.get("role")
            else:
                _lesson, role = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access(lesson_id)
            if role not in ("teacher", "student"):
                return
            if role == "student" and _room_control(lesson_id).get("student_editing") is False:
                socketio.emit("whiteboard_error", {"message": "Рисование на доске отключено"}, room=request.sid, namespace="/lesson")
                return
            pointer = payload.get("pointer") if isinstance(payload.get("pointer"), dict) else {}
            socketio.emit(
                "whiteboard_live_laser",
                {
                    "lesson_id": lesson_id,
                    "user_id": current_user.id,
                    "client_id": payload.get("client_id"),
                    "page_id": payload.get("page_id"),
                    "pointer": pointer,
                    "visible": payload.get("visible", True),
                    "color": payload.get("color"),
                    "width": payload.get("width") or payload.get("size"),
                    "is_start": bool(payload.get("is_start")),
                    "is_hover": bool(payload.get("is_hover")),
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
        except Exception as error:
            socketio.emit("whiteboard_error", {"message": str(error)}, room=request.sid, namespace="/lesson")

    @socketio.on("board_object_lock", namespace="/lesson")
    def _on_board_object_lock(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            raw_ids = payload.get("ids") or []
            if not isinstance(raw_ids, list) or not raw_ids:
                return
            object_ids = [str(item)[:120] for item in raw_ids[:50] if item]
            if not object_ids:
                return
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            role = (identity or {}).get("role")
            if not role:
                _lesson, role = _get_lesson_auth(lesson_id)
                identity = _lesson_presence.get(lesson_id, {}).get(current_user.id) or {}
            if role not in ("teacher", "student"):
                return
            if role != "teacher":
                control = _room_control(lesson_id)
                if control.get("freeze_student") or control.get("board_locked") or control.get("student_editing") is False:
                    socketio.emit("board_object_lock_denied", {
                        "lesson_id": lesson_id,
                        "page_id": str(payload.get("page_id") or "")[:96],
                        "drag_id": str(payload.get("drag_id") or "")[:96],
                        "denied": [{"id": oid, "reason": "readonly"} for oid in object_ids],
                    }, room=request.sid, namespace="/lesson")
                    return
            name = str((identity or {}).get("name") or getattr(current_user, "username", None) or "Участник")[:80]
            drag_id = str(payload.get("drag_id") or "")[:96]
            granted, denied, expires_at_ms = _acquire_object_locks(
                lesson_id=lesson_id,
                object_ids=object_ids,
                user_id=current_user.id,
                name=name,
                sid=request.sid,
                drag_id=drag_id,
            )
            page_id = str(payload.get("page_id") or "")[:96]
            if granted:
                socketio.emit(
                    "board_object_lock",
                    {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "drag_id": drag_id,
                        "ids": granted,
                        "user_id": current_user.id,
                        "name": name,
                        "expires_at": expires_at_ms,
                    },
                    room=_room(lesson_id),
                    namespace="/lesson",
                    include_self=False,
                )
            if denied:
                socketio.emit(
                    "board_object_lock_denied",
                    {
                        "lesson_id": lesson_id,
                        "page_id": page_id,
                        "drag_id": drag_id,
                        "denied": denied,
                    },
                    room=request.sid,
                    namespace="/lesson",
                )
        except Exception as error:
            logger.warning("board_object_lock failed: %s", error)
        finally:
            try:
                from core.db_models import db as _db
                _db.session.remove()
            except Exception:
                pass

    @socketio.on("board_object_unlock", namespace="/lesson")
    def _on_board_object_unlock(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            raw_ids = payload.get("ids")
            object_ids = [str(item)[:120] for item in raw_ids[:50] if item] if isinstance(raw_ids, list) else None
            drag_id = str(payload.get("drag_id") or "")[:96] or None
            released = _release_object_locks(
                lesson_id=lesson_id,
                user_id=current_user.id,
                object_ids=object_ids,
                drag_id=drag_id,
                sid=request.sid,
            )
            if released:
                socketio.emit(
                    "board_object_unlock",
                    {
                        "lesson_id": lesson_id,
                        "page_id": str(payload.get("page_id") or "")[:96],
                        "drag_id": drag_id,
                        "ids": released,
                        "user_id": current_user.id,
                    },
                    room=_room(lesson_id),
                    namespace="/lesson",
                    include_self=False,
                )
        except Exception as error:
            logger.warning("board_object_unlock failed: %s", error)

    @socketio.on("board_object_transform", namespace="/lesson")
    def _on_board_object_transform(data):
        # Strictly ephemeral transform stream: zero DB writes, zero Redis writes, include_self=False.
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            raw_items = payload.get("items")
            if not isinstance(raw_items, list) or not raw_items:
                return
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            role = (identity or {}).get("role")
            if not role:
                _lesson, role = _get_lesson_auth(lesson_id)
            if role not in ("teacher", "student"):
                return
            if role != "teacher":
                control = _room_control(lesson_id)
                if control.get("freeze_student") or control.get("board_locked") or control.get("student_editing") is False:
                    return
            drag_id = str(payload.get("drag_id") or "")[:96]
            seq = max(0, int(payload.get("seq") or 0))
            page_id = str(payload.get("page_id") or "")[:96]
            safe_items = []
            for item in raw_items[:50]:
                if not isinstance(item, dict):
                    continue
                oid = str(item.get("id") or "")[:120]
                if not oid:
                    continue
                owner = _object_lock_owner(lesson_id, oid)
                if owner and int(owner.get("user_id") or 0) != int(current_user.id):
                    continue
                if owner:
                    _renew_object_lock(lesson_id, oid, current_user.id, drag_id)
                clean: dict[str, Any] = {"id": oid}
                for key in ("x", "y", "w", "h", "dx", "dy", "rot"):
                    val = item.get(key)
                    if val is None:
                        continue
                    try:
                        num = float(val)
                        if math.isfinite(num) and abs(num) <= 100000:
                            clean[key] = round(num, 2)
                    except (TypeError, ValueError):
                        pass
                safe_items.append(clean)
            if not safe_items:
                return
            socketio.emit(
                "board_object_transform",
                {
                    "lesson_id": lesson_id,
                    "page_id": page_id,
                    "drag_id": drag_id,
                    "seq": seq,
                    "user_id": current_user.id,
                    "items": safe_items,
                },
                room=_room(lesson_id),
                namespace="/lesson",
                include_self=False,
            )
        except Exception as error:
            logger.warning("board_object_transform failed: %s", error)
        finally:
            try:
                from core.db_models import db as _db
                _db.session.remove()
            except Exception:
                pass

    @socketio.on("whiteboard_live_camera", namespace="/lesson")
    def _on_whiteboard_live_camera(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            role = (_lesson_presence.get(lesson_id, {}).get(current_user.id) or {}).get("role")
            if not role:
                _lesson, role = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access(lesson_id)
            # Only teacher / presenter broadcasts room camera; students send whiteboard_viewport for their outline.
            if role != "teacher":
                return
            if _room_control(lesson_id).get("canvas_sync") is False:
                return
            camera = payload.get("camera") if isinstance(payload.get("camera"), dict) else {}
            outgoing = {
                "lesson_id": lesson_id,
                "client_id": payload.get("client_id"),
                "sender_id": current_user.id,
                "role": role,
                "page_id": str(payload.get("page_id") or "")[:96],
                "frame_id": payload.get("frame_id"),
                "seq": int(payload.get("seq") or 0),
                "force": bool(payload.get("force")),
                "camera": {
                    "pan_x": max(-100000, min(100000, float(camera.get("pan_x") or 0))),
                    "pan_y": max(-100000, min(100000, float(camera.get("pan_y") or 0))),
                    "scale": max(_BOARD_CAMERA_MIN_SCALE, min(_BOARD_CAMERA_MAX_SCALE, float(camera.get("scale") or 1))),
                },
            }
            _lesson_camera_state[lesson_id] = outgoing
            socketio.emit("whiteboard_live_camera", outgoing, room=_room(lesson_id), namespace="/lesson", include_self=False)
        except Exception as error:
            logger.warning("whiteboard_live_camera failed: %s", error)
        finally:
            _release_socket_db_session()

    @socketio.on("whiteboard_viewport", namespace="/lesson")
    def _on_whiteboard_viewport(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            identity = _lesson_presence.get(lesson_id, {}).get(current_user.id)
            if not identity:
                _whiteboard_access = __import__("app.lessons.routes", fromlist=["_whiteboard_access"])._whiteboard_access
                _whiteboard_access(lesson_id)
                identity = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
            role = identity.get("role", "student")
            name = identity.get("name") or getattr(current_user, "username", None) or "Участник"
            color = identity.get("color") or _pointer_colors[int(current_user.id) % len(_pointer_colors)]
            outgoing = {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "role": role,
                "name": name,
                "color": color,
                "page_id": str(payload.get("page_id") or "")[:96],
                "mode": str(payload.get("mode") or "board")[:16],
                "interface_mode": str(payload.get("interface_mode") or ("pocket" if payload.get("device") == "pocket_os" else "desktop"))[:16],
                "device_type": str(payload.get("device_type") or "unknown")[:16],
                "input_type": str(payload.get("input_type") or "unknown")[:16],
                "client_id": str(payload.get("client_id") or "legacy")[:96],
                "client_started_at": max(0, int(payload.get("client_started_at") or 0)),
                "sequence": max(0, int(payload.get("sequence") or 0)),
                "viewport": {
                    "world_x": float(payload.get("world_x") or 0),
                    "world_y": float(payload.get("world_y") or 0),
                    "world_w": max(10, float(payload.get("world_w") or 100)),
                    "world_h": max(10, float(payload.get("world_h") or 100)),
                },
                "is_mobile": bool(payload.get("is_mobile", False)),
                "device": str(payload.get("device") or "desktop")[:16],
                "terminal_open": bool(payload.get("terminal_open", False)),
                "updated_at": int(time() * 1000),
            }
            socketio.emit("whiteboard_viewport", outgoing, room=_room(lesson_id), namespace="/lesson", include_self=False)
        except Exception as error:
            logger.warning("whiteboard_viewport failed: %s", error)
        finally:
            _release_socket_db_session()

    @socketio.on("whiteboard_show_here", namespace="/lesson")
    def _on_whiteboard_show_here(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            payload = data or {}
            lesson_id = int(payload.get("lesson_id"))
            role = (_lesson_presence.get(lesson_id, {}).get(current_user.id) or {}).get("role")
            if not role:
                _lesson, role = _get_lesson_auth(lesson_id)
            if role != "teacher":
                socketio.emit("whiteboard_error", {"message": "Показать здесь доступно только преподавателю"}, room=request.sid, namespace="/lesson")
                return

            outgoing = {
                "lesson_id": lesson_id,
                "teacher_id": current_user.id,
                "target_user_id": payload.get("target_user_id"),
                "page_id": str(payload.get("page_id") or "")[:96],
                "world_x": float(payload.get("world_x") or 0),
                "world_y": float(payload.get("world_y") or 0),
                "world_w": float(payload.get("world_w") or 0),
                "world_h": float(payload.get("world_h") or 0),
                "center_x": float(payload.get("center_x") or 0),
                "center_y": float(payload.get("center_y") or 0),
                "scale": max(_BOARD_CAMERA_MIN_SCALE, min(_BOARD_CAMERA_MAX_SCALE, float(payload.get("scale") or 1.0))),
                "timestamp": int(time() * 1000),
            }
            socketio.emit("whiteboard_show_here", outgoing, room=_room(lesson_id), namespace="/lesson", include_self=False)
        except Exception as error:
            logger.warning("whiteboard_show_here failed: %s", error)
        finally:
            _release_socket_db_session()


    @socketio.on("whiteboard_reaction", namespace="/lesson")
    def _on_whiteboard_reaction(data):
        _sync_socket_user()
        if not current_user.is_authenticated:
            return
        try:
            lesson_id = int((data or {}).get("lesson_id"))
            from flask_socketio import join_room
            join_room(_room(lesson_id))
            from app.lessons.routes import _whiteboard_access
            _whiteboard_access(lesson_id)
        except Exception:
            return
        reaction = (data or {}).get("reaction") or "Поддерживаю"
        if current_user.is_student():
            try:
                from core.db_models import Student
                from app.utils.achievement_service import grant_achievement
                stu = Student.query.filter_by(user_id=current_user.id).first()
                if stu:
                    grant_achievement(stu, 'lesson_chat_active', commit=True)
            except Exception:
                pass
        identity = _lesson_presence.get(lesson_id, {}).get(current_user.id, {})
        socketio.emit(
            "whiteboard_reaction",
            {
                "lesson_id": lesson_id,
                "user_id": current_user.id,
                "name": identity.get("name") or getattr(current_user, "username", None) or "Участник",
                "reaction": str(reaction)[:32],
            },
            room=f"lesson:{lesson_id}",
            namespace="/lesson",
            include_self=False,
        )


def emit_lesson_tasks_updated(lesson_id: int, assignment_type: str, task: dict | None = None, *, teacher_only: bool = False) -> None:
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None) or _socketio_instance
        if sio:
            payload = {
                "lesson_id": lesson_id,
                "assignment_type": (assignment_type or "homework"),
            }
            if task:
                teacher_task = dict(task)
                student_task = dict(task)
                if not student_task.get("answer_visible_to_student", False):
                    student_task["answer"] = ""
                sio.emit("lesson_tasks_updated", {**payload, "task": teacher_task}, room=_teacher_room(lesson_id), namespace="/lesson")
                if not teacher_only:
                    sio.emit("lesson_tasks_updated", {**payload, "task": student_task}, room=_student_room(lesson_id), namespace="/lesson")
            else:
                sio.emit(
                    "lesson_tasks_updated",
                    payload,
                    room=_room(lesson_id),
                    namespace="/lesson",
                )
    except Exception as e:
        logger.warning("emit_lesson_tasks_updated failed: %s", e)


def emit_lesson_finished(lesson_id: int, payload: dict = None) -> None:
    """Notify student and room participants immediately when teacher completes lesson."""
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None)
        if sio:
            sio.emit(
                "lesson_finished",
                payload or {"lesson_id": lesson_id},
                room=_room(lesson_id),
                namespace="/lesson",
            )
    except Exception as e:
        logger.warning("emit_lesson_finished failed: %s", e)


def emit_lesson_message_new(lesson_id: int, payload: dict) -> None:
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None)
        if sio:
            sio.emit(
                "lesson_message_new",
                {"lesson_id": lesson_id, "message": payload},
                room=_room(lesson_id),
                namespace="/lesson",
            )
    except Exception as e:
        logger.warning("emit_lesson_message_new failed: %s", e)


def emit_lesson_studio_updated(lesson_id: int, state: dict, status: str | None = None) -> None:
    """Synchronize the teacher's lesson controls with the student's studio."""
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None)
        if sio:
            sio.emit(
                "lesson_studio_updated",
                {"lesson_id": lesson_id, "state": state, "status": status},
                room=_room(lesson_id),
                namespace="/lesson",
            )
    except Exception as e:
        logger.warning("emit_lesson_studio_updated failed: %s", e)


def _emit_lesson_role_event(lesson_id: int, event: str, payload: dict, roles: set[str], *, user_id: int | None = None) -> None:
    """Send private lesson-room data only to the intended participant roles."""
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None) or _socketio_instance
        if not sio:
            return
        if roles == {"teacher"}:
            sio.emit(event, payload, room=_teacher_room(int(lesson_id)), namespace="/lesson")
            return
        if roles == {"teacher", "student"}:
            sio.emit(event, payload, room=_room(int(lesson_id)), namespace="/lesson")
            return
        active_users = _get_active_presence(int(lesson_id))
        for info in active_users:
            participant_id = info.get("user_id")
            if info.get("role") not in roles and participant_id != user_id:
                continue
            sid = info.get("sid")
            if sid:
                sio.emit(event, payload, room=sid, namespace="/lesson")
    except Exception as exc:
        logger.warning("%s failed: %s", event, exc)


def emit_lesson_student_notes_updated(lesson_id: int, notes: str, author_id: int | None = None, revision: str = "") -> None:
    _emit_lesson_role_event(
        lesson_id,
        "lesson_student_notes_updated",
        {"lesson_id": lesson_id, "notes": notes or "", "author_id": author_id, "revision": revision},
        {"teacher", "student"},
        user_id=author_id,
    )


def emit_lesson_material_added(lesson_id: int, material: dict) -> None:
    _emit_lesson_role_event(
        lesson_id,
        "lesson_material_added",
        {
            "lesson_id": lesson_id,
            "material": {key: material.get(key) for key in ("name", "url", "type", "size")},
        },
        {"teacher", "student"},
    )


def emit_lesson_private_note_updated(lesson_id: int, note: str) -> None:
    _emit_lesson_role_event(
        lesson_id,
        "lesson_private_note_updated",
        {"lesson_id": lesson_id, "note": note or ""},
        {"teacher"},
    )


def emit_lesson_studio_pointer(lesson_id: int, pointer: dict) -> None:
    """Send a transient board/page pointer without writing high-frequency events to PostgreSQL."""
    try:
        from flask import current_app
        sio = getattr(current_app, "socketio", None)
        if sio:
            sio.emit(
                "lesson_studio_pointer",
                {"lesson_id": lesson_id, "pointer": pointer},
                room=_room(lesson_id),
                namespace="/lesson",
            )
    except Exception as exc:
        logger.warning("emit_lesson_studio_pointer failed: %s", exc)
