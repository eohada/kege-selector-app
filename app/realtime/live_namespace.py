"""Отдельный Socket.IO namespace /live с жёсткой изоляцией окружений prod <-> sandbox."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any

from app.realtime.auth import (
    PROTOCOL_VERSION,
    VALID_ENVS,
    compute_allowed_rooms,
    get_live_env,
    mint_live_token,
    resolve_env_from_host,
    verify_live_token,
)
from app.realtime.events import (
    live_channel_for_env,
    register_local_dispatcher,
)

logger = logging.getLogger(__name__)

LIVE_NAMESPACE = "/live"
_listener_lock = threading.Lock()
_listener_started = False


def _deliver_local(socketio, env: str, envelope: dict[str, Any], full_rooms: list[str]) -> None:
    """Доставляет событие клиентам ЭТОГО процесса в /live без обратной публикации в RedisManager."""
    prefix = f"{env}:"
    for room in full_rooms:
        if not isinstance(room, str) or not room.startswith(prefix):
            logger.warning("Dropped live event with mismatched room=%r for env=%s", room, env)
            continue
        try:
            # ignore_queue=True предотвращает повторную отправку через RedisManager Socket.IO
            socketio.server.emit(
                "live:event",
                envelope,
                room=room,
                namespace=LIVE_NAMESPACE,
                ignore_queue=True,
            )
        except TypeError:
            # Fallback для тестовых версий python-socketio без параметра ignore_queue
            socketio.emit("live:event", envelope, to=room, namespace=LIVE_NAMESPACE)
        except Exception as exc:
            logger.debug("Live local emit failed for room=%s: %s", room, exc)


def _start_redis_listener(socketio, app=None) -> None:
    global _listener_started
    with _listener_lock:
        if _listener_started:
            return
        redis_url = str(
            (app.config.get("LIVE_REDIS_URL") if app is not None else None)
            or (app.config.get("SOCKETIO_MESSAGE_QUEUE") if app is not None else None)
            or (app.config.get("REDIS_URL") if app is not None else None)
            or os.environ.get("LIVE_REDIS_URL")
            or os.environ.get("REDIS_URL")
            or ""
        ).strip()
        if not redis_url.startswith(("redis://", "rediss://")):
            return
        if app is not None and app.config.get("TESTING") and not app.config.get("LIVE_FORCE_REDIS"):
            return
        # Запускаем слушатель только в socketio/eventlet процессе или если явно разрешён
        if app is not None and getattr(socketio, "async_mode", "threading") != "eventlet":
            if not app.config.get("LIVE_ENABLE_THREADING_LISTENER"):
                return
        _listener_started = True

    channels = [live_channel_for_env(env) for env in VALID_ENVS]

    def _run_listener() -> None:
        import redis

        while True:
            pubsub = None
            client = None
            try:
                client = redis.Redis.from_url(
                    redis_url,
                    socket_connect_timeout=5,
                    socket_timeout=None,
                    health_check_interval=30,
                    decode_responses=True,
                )
                pubsub = client.pubsub(ignore_subscribe_messages=True)
                pubsub.subscribe(*channels)
                logger.info("BooStudy Live Redis listener subscribed to %s", channels)
                for message in pubsub.listen():
                    if not message or message.get("type") != "message":
                        continue
                    ch = str(message.get("channel") or "")
                    if ":" not in ch:
                        continue
                    ch_env = ch.split(":", 1)[1]
                    if ch_env not in VALID_ENVS:
                        continue
                    try:
                        data = json.loads(message.get("data") or "{}")
                    except Exception:
                        continue
                    if not isinstance(data, dict):
                        continue
                    # Двойной барьер: env в сообщении обязан совпадать с env канала.
                    if str(data.get("env") or "") != ch_env:
                        logger.warning("Blocked live envelope env mismatch: ch=%s payload=%r", ch_env, data.get("env"))
                        continue
                    envelope = data.get("envelope")
                    rooms = data.get("rooms")
                    if not isinstance(envelope, dict) or not isinstance(rooms, list):
                        continue
                    if str(envelope.get("env") or "") != ch_env:
                        continue
                    _deliver_local(socketio, ch_env, envelope, rooms)
            except Exception as exc:
                logger.warning("BooStudy Live Redis listener error (%s), retrying in 2s", exc)
                try:
                    if pubsub is not None:
                        pubsub.close()
                except Exception:
                    pass
                try:
                    if client is not None:
                        client.close()
                except Exception:
                    pass
                time.sleep(2)

    socketio.start_background_task(_run_listener)


def register_live_namespace(socketio, app=None) -> None:
    """Регистрирует изолированный namespace /live. Не трогает /lesson, /sandbox, /task_workspace, /presence."""
    from flask import request, session as flask_session
    from flask_login import current_user
    from flask_socketio import emit, join_room, leave_room

    sid_rooms: dict[str, list[str]] = {}
    sid_claims: dict[str, dict[str, Any]] = {}

    register_local_dispatcher(lambda env, envelope, full_rooms: _deliver_local(socketio, env, envelope, full_rooms))
    _start_redis_listener(socketio, app=app)

    def _extract_expected_env() -> str | None:
        origin = request.headers.get("Origin")
        host = request.headers.get("X-Forwarded-Host") or request.headers.get("Host")
        env_from_origin = resolve_env_from_host(origin)
        env_from_host = resolve_env_from_host(host)
        if env_from_origin and env_from_host and env_from_origin != env_from_host:
            return "__mismatch__"
        return env_from_host or env_from_origin

    def _apply_rooms(sid: str, claims: dict[str, Any]) -> list[str]:
        old_rooms = sid_rooms.get(sid) or []
        new_rooms = compute_allowed_rooms(claims)
        for room in old_rooms:
            if room not in new_rooms:
                leave_room(room)
        for room in new_rooms:
            join_room(room)
        sid_rooms[sid] = new_rooms
        sid_claims[sid] = claims
        return new_rooms

    @socketio.on("connect", namespace=LIVE_NAMESPACE)
    def _on_live_connect(auth=None):
        expected_env = _extract_expected_env()
        if expected_env == "__mismatch__":
            logger.warning("BooStudy Live rejected connect due to Origin/Host env mismatch")
            return False

        token = None
        if isinstance(auth, dict):
            token = auth.get("token")
        if not token:
            token = request.args.get("token")

        claims = None
        if token:
            claims = verify_live_token(token, expected_env=expected_env)
            if not claims:
                logger.info("BooStudy Live rejected invalid/expired token (expected_env=%s)", expected_env)
                return False
        else:
            # Fallback только для same-origin сессии (prod/dev/unit-tests)
            server_env = get_live_env(app=app)
            if expected_env and expected_env != server_env:
                return False
            if not getattr(current_user, "is_authenticated", False):
                return False
            try:
                fallback_token = mint_live_token(current_user, session_obj=flask_session, env=server_env)
                claims = verify_live_token(fallback_token, expected_env=server_env)
            except Exception as exc:
                logger.debug("BooStudy Live fallback auth error: %s", exc)
                return False

        if not claims:
            return False

        rooms = _apply_rooms(request.sid, claims)
        emit(
            "live:ready",
            {
                "protocol": PROTOCOL_VERSION,
                "env": claims["env"],
                "user_id": claims["uid"],
                "role": claims["role"],
                "impersonator_id": claims.get("imp"),
                "rooms_count": len(rooms),
                "server_ts": int(time.time()),
            },
        )
        return True

    @socketio.on("disconnect", namespace=LIVE_NAMESPACE)
    def _on_live_disconnect():
        sid_rooms.pop(request.sid, None)
        sid_claims.pop(request.sid, None)

    @socketio.on("live:ping", namespace=LIVE_NAMESPACE)
    def _on_live_ping(data=None):
        claims = sid_claims.get(request.sid)
        if not claims:
            return
        emit(
            "live:pong",
            {
                "protocol": PROTOCOL_VERSION,
                "env": claims["env"],
                "ts": int(time.time()),
                "echo": data.get("ts") if isinstance(data, dict) else None,
            },
        )

    @socketio.on("live:refresh_token", namespace=LIVE_NAMESPACE)
    def _on_live_refresh_token(data=None):
        if not isinstance(data, dict) or not data.get("token"):
            emit("live:error", {"code": "invalid_token", "message": "Token is required"})
            return
        current_claims = sid_claims.get(request.sid)
        expected_env = _extract_expected_env() or (current_claims["env"] if current_claims else None)
        if expected_env == "__mismatch__":
            emit("live:error", {"code": "env_mismatch", "message": "Environment mismatch"})
            return
        new_claims = verify_live_token(data.get("token"), expected_env=expected_env)
        if not new_claims:
            emit("live:error", {"code": "invalid_token", "message": "Token rejected"})
            return
        # Никогда не разрешаем смену окружения в пределах одного соединения.
        if current_claims and new_claims["env"] != current_claims["env"]:
            emit("live:error", {"code": "env_mismatch", "message": "Cannot switch environment"})
            return
        rooms = _apply_rooms(request.sid, new_claims)
        emit(
            "live:ready",
            {
                "protocol": PROTOCOL_VERSION,
                "env": new_claims["env"],
                "user_id": new_claims["uid"],
                "role": new_claims["role"],
                "impersonator_id": new_claims.get("imp"),
                "rooms_count": len(rooms),
                "server_ts": int(time.time()),
            },
        )

    # Жёстко блокируем любые попытки клиента вручную подписаться на чужую комнату
    def _reject_manual_subscribe(data=None):
        logger.warning("BooStudy Live blocked manual room subscribe attempt from sid=%s payload=%r", request.sid, data)
        emit("live:error", {"code": "forbidden", "message": "Manual room subscription is not allowed"})
        return {"ok": False, "error": "forbidden"}

    for forbidden_event in ("join", "join_room", "subscribe", "watch", "live:join", "live:subscribe"):
        socketio.on_event(forbidden_event, _reject_manual_subscribe, namespace=LIVE_NAMESPACE)
