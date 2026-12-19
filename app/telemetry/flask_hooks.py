"""Centralized Flask & Celery telemetry hooks for BooStudy / ORISTERA.

Captures:
  - All mutating user actions across ALL roles (normalized to Command Center contract)
  - Explicit 4xx/5xx HTTP errors (excluding harmless bot 404 probes)
  - Unhandled Python exceptions (got_request_exception)
  - Hidden errors inside HTTP 200 JSON bodies ({"ok": false} / {"success": false} / {"error": ...})
  - Hidden errors placed into Flask flash() (error / danger / warning)
  - Celery task_failure / task_retry (including SoftTimeLimitExceeded)
  - Client-side JS/fetch errors via rate-limited POST /api/telemetry/client-error
"""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
import uuid
from collections import deque
from typing import Any

from flask import g, got_request_exception, jsonify, request, session
from sqlalchemy.orm.exc import DetachedInstanceError

from app.telemetry.product_events import (
    emit_product_event,
    normalize_actor_role,
    sanitize_payload,
    sanitize_text,
)

_MAX_CLIENT_ERROR_BODY = 16 * 1024
_CLIENT_ERROR_RATE_LIMIT = 20  # max events per minute per session/IP
_CLIENT_ERROR_WINDOW_SEC = 60.0
_MAX_INSPECT_JSON_BYTES = 256 * 1024

_rate_lock = threading.Lock()
_rate_buckets: dict[str, deque[float]] = {}

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

_NOISE_GET_PREFIXES = (
    "/static/",
    "/font/",
    "/health",
    "/ready",
    "/favicon.ico",
    "/api/presence/",
    "/api/telemetry/",
    "/api/audit-log",
    "/.well-known/",
)

_BOT_PROBE_PREFIXES = (
    "/.env",
    "/.git",
    "/.svn",
    "/.hg",
    "/.aws",
    "/wp-",
    "/xmlrpc.php",
    "/favicon.ico",
    "/apple-touch-icon",
    "/robots.txt",
)

# Ordered human-readable route mapping rules: (regex, method_hint_or_None, section, action_template)
_ROUTE_RULES: list[tuple[re.Pattern[str], str | None, str, str]] = [
    # Расписание и уроки
    (re.compile(r"^/(?:sandbox/)?(?:api/)?schedule/(?:create[-_]lesson|create)$"), "POST", "Расписание и уроки", "Назначил урок в расписании"),
    (re.compile(r"^/(?:schedule/)?(?:api/)?schedule/(?:lesson/)?(?P<id>\d+)/reschedule$"), None, "Расписание и уроки", "Перенёс урок"),
    (re.compile(r"^/schedule/reschedule/(?P<id>\d+)$"), None, "Расписание и уроки", "Перенёс урок"),
    (re.compile(r"^/(?:sandbox/)?(?:api/)?schedule/(?:update[-_]lesson|update)/(?P<id>\d+)$"), None, "Расписание и уроки", "Изменил урок в расписании"),
    (re.compile(r"^/schedule/api/lesson/(?P<id>\d+)/set-status$"), "POST", "Расписание и уроки", "Изменил статус урока"),
    (re.compile(r"^/schedule/api/lesson/(?P<id>\d+)/update$"), "POST", "Расписание и уроки", "Обновил урок"),
    (re.compile(r"^/(?:schedule/)?(?:api/)?schedule/(?:api/lesson/(?P<id>\d+)/delete|delete_lesson/(?P<id2>\d+))$"), None, "Расписание и уроки", "Удалил урок из расписания"),
    (re.compile(r"^/api/schedule/bulk_delete_lessons$"), "POST", "Расписание и уроки", "Массово удалил уроки"),
    (re.compile(r"^/api/schedule/recurring/create$"), "POST", "Расписание и уроки", "Создал регулярную серию уроков"),
    (re.compile(r"^/api/schedule/recurring/reschedule-instance$"), "POST", "Расписание и уроки", "Перенёс занятие из серии"),
    (re.compile(r"^/api/schedule/recurring/cancel-instance$"), "POST", "Расписание и уроки", "Отменил занятие из серии"),
    (re.compile(r"^/api/schedule/recurring/update-future$"), "POST", "Расписание и уроки", "Обновил будущие занятия серии"),
    (re.compile(r"^/schedule/templates/api/"), None, "Расписание и уроки", "Изменил шаблон расписания"),
    (re.compile(r"^/lesson/(?P<id>\d+)/start$"), "POST", "Уроки", "Запустил урок"),
    (re.compile(r"^/lesson/(?P<id>\d+)/complete$"), "POST", "Уроки", "Завершил урок"),
    (re.compile(r"^/lesson/(?P<id>\d+)/delete$"), "POST", "Уроки", "Удалил урок"),
    (re.compile(r"^/lesson/(?P<id>\d+)/edit$"), "POST", "Уроки", "Отредактировал урок"),
    (re.compile(r"^/lesson/(?P<id>\d+)/studio/finish$"), "POST", "Уроки", "Завершил урок в студии"),
    (re.compile(r"^/lesson/(?P<id>\d+)/studio/"), "POST", "Уроки", "Обновил данные урока в студии"),
    (re.compile(r"^/api/lesson_room/check_task$"), "POST", "Уроки", "Проверил задачу на уроке"),
    # Домашние задания и тренажёр
    (re.compile(r"^/assignments/distribute$"), "POST", "Домашние задания", "Выдал домашнее задание"),
    (re.compile(r"^/assignments/api/create/draft$"), "POST", "Домашние задания", "Сохранил черновик ДЗ"),
    (re.compile(r"^/assignments/api/import-ai-json$"), "POST", "Домашние задания", "Импортировал ДЗ из AI JSON"),
    (re.compile(r"^/assignments/(?P<id>\d+)/update$"), None, "Домашние задания", "Обновил домашнее задание"),
    (re.compile(r"^/assignments/(?P<id>\d+)/tasks$"), "POST", "Домашние задания", "Изменил задачи в ДЗ"),
    (re.compile(r"^/assignments/(?P<id>\d+)/archive$"), "POST", "Домашние задания", "Архивировал домашнее задание"),
    (re.compile(r"^/assignments/(?P<id>\d+)/duplicate$"), "POST", "Домашние задания", "Дублировал домашнее задание"),
    (re.compile(r"^/assignments/(?P<id>\d+)/reviews/bulk$"), "POST", "Домашние задания", "Массово проверил работы"),
    (re.compile(r"^/submissions/(?P<id>\d+)/quick-return$"), "POST", "Домашние задания", "Вернул работу на доработку"),
    (re.compile(r"^/submissions/(?P<id>\d+)/revoke$"), "POST", "Домашние задания", "Отозвал сдачу ДЗ"),
    (re.compile(r"^/submissions/"), None, "Домашние задания", "Действие со сдачей ДЗ"),
    (re.compile(r"^/(?:api/)?(?:trainer|practice|task[-_]workspace)/"), None, "Тренажёр и ДЗ", "Сохранил или проверил ответ"),
    # Профиль и авторизация
    (re.compile(r"^/(?:auth/)?login$"), "POST", "Профиль и авторизация", "Попытка входа в аккаунт"),
    (re.compile(r"^/(?:auth/)?logout$"), None, "Профиль и авторизация", "Вышел из аккаунта"),
    (re.compile(r"^/(?:auth/)?register"), "POST", "Профиль и авторизация", "Регистрация аккаунта"),
    (re.compile(r"^/api/parent/"), None, "Профиль и авторизация", "Изменил привязку родителя и ученика"),
    (re.compile(r"^/(?:profile|settings|api/profile|api/settings)"), None, "Профиль и настройки", "Обновил настройки профиля"),
    # Админка и пользователи
    (re.compile(r"^/admin/"), None, "Админка", "Административное действие"),
    (re.compile(r"^/api/user/(?P<id>\d+)/lessons-remaining$"), "POST", "Админка и оплаты", "Изменил баланс уроков"),
    (re.compile(r"^/(?:billing|api/billing|promo)/"), None, "Оплаты и тарифы", "Операция с тарифом или оплатой"),
    # Песочница задач (Python Task Sandbox)
    (re.compile(r"run[-_]code|python[-_]sandbox|code[-_]judge"), None, "Песочница задач", "Запустил код в песочнице"),
    # Уведомления / Telegram
    (re.compile(r"^/(?:api/)?telegram/"), None, "Уведомления / Telegram", "Операция с привязкой Telegram"),
    (re.compile(r"^/(?:api/)?(?:notifications|reminders)/"), None, "Уведомления", "Изменил уведомление или напоминание"),
    # Группы / Ученики / Теория
    (re.compile(r"^/(?:students|groups)/"), None, "Ученики и группы", "Изменил данные ученика или группы"),
    (re.compile(r"^/(?:theory|library|courses)/"), None, "Теория и курсы", "Изменил учебные материалы"),
]

_FALLBACK_SECTION_MAP = (
    ("/schedule", "Расписание и уроки"),
    ("/lesson", "Уроки"),
    ("/assignment", "Домашние задания"),
    ("/submission", "Домашние задания"),
    ("/student", "Ученики и группы"),
    ("/group", "Ученики и группы"),
    ("/admin", "Админка"),
    ("/auth", "Профиль и авторизация"),
    ("/billing", "Оплаты и тарифы"),
    ("/telegram", "Уведомления / Telegram"),
    ("/notification", "Уведомления"),
    ("/reminder", "Уведомления"),
    ("/theory", "Теория и курсы"),
    ("/library", "Теория и курсы"),
    ("/sandbox", "Песочница"),
    ("/api/", "API платформы"),
)

_METHOD_VERB = {
    "POST": "Выполнил действие",
    "PUT": "Обновил данные",
    "PATCH": "Изменил данные",
    "DELETE": "Удалил запись",
    "GET": "Открыл страницу",
}

_CELERY_TASK_TITLES = {
    "app.tasks.telegram_dispatch.telegram_delivery_dispatch_task": "Рассылка очереди Telegram",
    "app.tasks.telegram_dispatch.telegram_delivery_recovery_task": "Восстановление очереди Telegram",
    "app.tasks.telegram_dispatch.telegram_notify_user_task": "Уведомление пользователю в Telegram",
    "app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task": "Напоминания об уроках (Telegram)",
    "app.tasks.telegram_deadlines.telegram_deadline_reminders_task": "Напоминания о дедлайнах (Telegram)",
    "app.tasks.telegram_daily_digest.telegram_daily_digest_task": "Ежедневная сводка (Telegram)",
    "app.tasks.timespace_reminders.process_reminders_task": "Напоминания TimeSpace",
    "app.tasks.code_check": "Проверка кода задачи",
    "app.tasks.submissions": "Обработка сдачи ДЗ",
    "app.video_learning.tasks": "Обработка видеоурока",
}


def _resolve_actor() -> tuple[str, str, str]:
    """Safely extract (actor_role, actor_id, actor_name) from current Flask request context."""
    try:
        from flask_login import current_user

        if current_user is None or not getattr(current_user, "is_authenticated", False):
            return ("guest", "", "Гость")
        uid = str(getattr(current_user, "id", "") or "")
        username = str(getattr(current_user, "username", "") or "").strip()
        raw_role = getattr(current_user, "role", None)
        # Honor sandbox impersonation only when user actually has sandbox_role in session
        try:
            sb_role = session.get("sandbox_role")
            if sb_role and raw_role == "creator":
                raw_role = raw_role  # keep creator attributed accurately
        except Exception:
            pass
        norm_role = normalize_actor_role(raw_role)
        # Double check helper flags if role string was compound or custom
        if norm_role == "guest":
            for check, mapped in (
                ("is_creator", "creator"),
                ("is_chief_admin", "admin"),
                ("is_admin", "admin"),
                ("is_tutor", "tutor"),
                ("is_parent", "parent"),
                ("is_student", "student"),
            ):
                fn = getattr(current_user, check, None)
                if callable(fn):
                    try:
                        if fn():
                            norm_role = mapped
                            break
                    except Exception:
                        pass
        return (norm_role, uid, username or uid or "Пользователь")
    except (DetachedInstanceError, RuntimeError, Exception):
        return ("guest", "", "Гость")


def _extract_target(path: str, match: re.Match[str] | None, payload: Any = None) -> str:
    parts: list[str] = []
    if match is not None:
        gd = match.groupdict()
        item_id = gd.get("id") or gd.get("id2")
        if item_id:
            if "lesson" in path or "schedule" in path:
                parts.append(f"Урок #{item_id}")
            elif "assignment" in path:
                parts.append(f"ДЗ #{item_id}")
            elif "submission" in path:
                parts.append(f"Сдача #{item_id}")
            else:
                parts.append(f"ID #{item_id}")
    if isinstance(payload, dict):
        for key, label in (
            ("student_name", "Ученик"),
            ("lesson_date", "Дата"),
            ("date", "Дата"),
            ("student_id", "Ученик #"),
            ("lesson_id", "Урок #"),
            ("assignment_id", "ДЗ #"),
        ):
            val = payload.get(key)
            if val not in (None, "", []):
                sval = sanitize_text(val, max_len=48)
                piece = f"{label}{sval}" if label.endswith("#") else f"{label}: {sval}"
                if piece not in parts:
                    parts.append(piece)
            if len(parts) >= 3:
                break
    return " · ".join(parts)[:220]


def _describe_request(method: str, path: str, endpoint: str | None, payload: Any = None) -> tuple[str, str, str]:
    for pat, method_hint, section, action in _ROUTE_RULES:
        if method_hint and method_hint != method:
            continue
        m = pat.search(path)
        if m:
            return (section, action, _extract_target(path, m, payload))
    pl = path.lower()
    section = "Платформа"
    for prefix, sec in _FALLBACK_SECTION_MAP:
        if pl.startswith(prefix):
            section = sec
            break
    verb = _METHOD_VERB.get(method, method)
    ep_short = (endpoint or "").split(".")[-1] if endpoint else ""
    if ep_short:
        action = f"{verb} ({ep_short})"
    else:
        action = f"{verb}: {path[:80]}"
    return (section, action, _extract_target(path, None, payload))


def _is_bot_probe_404(path: str, status_code: int) -> bool:
    if status_code != 404:
        return False
    pl = (path or "").lower()
    if any(pl.startswith(p) for p in _BOT_PROBE_PREFIXES):
        return True
    if pl.endswith((".map", ".php", ".env", ".ico")):
        return True
    return False


def _detect_hidden_json_error(response) -> tuple[str, str] | None:
    """Inspect non-streaming JSON responses for hidden errors at HTTP 200 without mutating body."""
    try:
        if getattr(response, "direct_passthrough", False) or getattr(response, "is_streamed", False):
            return None
        ctype = str(getattr(response, "content_type", "") or "").lower()
        if "json" not in ctype:
            return None
        cl = response.content_length
        if cl is not None and cl > _MAX_INSPECT_JSON_BYTES:
            return None
        raw = response.get_data(as_text=True)
        if not raw or len(raw) > _MAX_INSPECT_JSON_BYTES:
            return None
        data = json.loads(raw)
        if not isinstance(data, dict):
            return None
        if data.get("ok") is False or data.get("success") is False:
            err = data.get("error") or data.get("message") or data.get("errors") or "ok=false"
            code = str(data.get("error_code") or data.get("code") or "HIDDEN_JSON_ERROR")[:80]
            return (sanitize_text(err, max_len=400), code)
        if data.get("error"):
            code = str(data.get("error_code") or data.get("code") or "HIDDEN_JSON_ERROR")[:80]
            return (sanitize_text(data.get("error"), max_len=400), code)
        errs = data.get("errors")
        if errs and isinstance(errs, (list, dict)) and len(errs) > 0:
            return (sanitize_text(errs, max_len=400), "HIDDEN_JSON_ERRORS")
        return None
    except Exception:
        return None


def _peek_flash_errors() -> tuple[str, str] | None:
    """Read-only peek at Flask flash queue for error/danger/warning messages."""
    try:
        flashes = session.get("_flashes")
        if not isinstance(flashes, list) or not flashes:
            return None
        found_level = ""
        messages: list[str] = []
        for item in flashes:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            cat = str(item[0] or "").lower()
            if cat in {"error", "danger"}:
                found_level = "error"
                messages.append(sanitize_text(item[1], max_len=200))
            elif cat == "warning":
                if found_level != "error":
                    found_level = "warning"
                messages.append(sanitize_text(item[1], max_len=200))
        if not messages:
            return None
        return (found_level, "; ".join(messages)[:450])
    except Exception:
        return None


def _check_client_error_rate_limit(key: str) -> bool:
    now = time.monotonic()
    cutoff = now - _CLIENT_ERROR_WINDOW_SEC
    with _rate_lock:
        bucket = _rate_buckets.get(key)
        if bucket is None:
            bucket = deque()
            _rate_buckets[key] = bucket
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= _CLIENT_ERROR_RATE_LIMIT:
            return False
        bucket.append(now)
        # Keep dict bounded
        if len(_rate_buckets) > 2000:
            stale = [k for k, dq in _rate_buckets.items() if not dq or dq[-1] < cutoff]
            for k in stale[:500]:
                _rate_buckets.pop(k, None)
        return True


def _human_celery_task(name: str) -> str:
    if name in _CELERY_TASK_TITLES:
        return _CELERY_TASK_TITLES[name]
    for prefix, title in _CELERY_TASK_TITLES.items():
        if name.startswith(prefix):
            return title
    return name.split(".")[-1] if name else "Фоновая задача"


def register_flask_telemetry(app) -> None:
    """Attach non-blocking product event & hidden-error hooks to a Flask app."""
    if app.extensions.get("oristera_product_events"):
        return
    app.extensions["oristera_product_events"] = True

    @app.before_request
    def _oristera_telemetry_before():
        try:
            g._oristera_req_start = time.monotonic()
            g._oristera_req_id = sanitize_text(request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16], max_len=64)
            g._oristera_exc_recorded = False
        except Exception:
            pass

    @app.after_request
    def _oristera_telemetry_after(response):
        try:
            path = request.path or "/"
            method = (request.method or "GET").upper()
            status_code = int(getattr(response, "status_code", 200) or 200)

            # Skip internal telemetry intake to avoid loops
            if path.startswith("/api/telemetry/client-error"):
                return response

            if getattr(g, "_oristera_exc_recorded", False):
                return response

            if _is_bot_probe_404(path, status_code):
                return response

            is_noise_get = method == "GET" and any(path.startswith(p) for p in _NOISE_GET_PREFIXES)
            hidden_json = _detect_hidden_json_error(response) if status_code < 400 else None
            flash_err = _peek_flash_errors()
            is_http_err = status_code >= 400
            is_mutating = method in _MUTATING_METHODS

            if is_noise_get and not is_http_err and not hidden_json:
                return response
            if not is_mutating and not is_http_err and not hidden_json and not flash_err:
                return response

            started = getattr(g, "_oristera_req_start", None)
            duration_ms = int((time.monotonic() - started) * 1000) if started is not None else None
            req_id = str(getattr(g, "_oristera_req_id", "") or "")
            actor_role, actor_id, actor_name = _resolve_actor()

            # Read JSON request metadata safely only for mutating calls (never log passwords/tokens)
            req_payload = None
            if is_mutating and getattr(request, "is_json", False):
                try:
                    if (request.content_length or 0) <= 65536:
                        req_payload = request.get_json(silent=True)
                except Exception:
                    req_payload = None

            section, action, target = _describe_request(method, path, request.endpoint, req_payload)

            ev_status = "ok"
            err_code = ""
            err_summary = ""
            if status_code >= 500:
                ev_status = "error"
                err_code = f"HTTP_{status_code}"
                err_summary = f"Ошибка сервера HTTP {status_code} при обращении к {path[:80]}"
            elif status_code >= 400:
                ev_status = "warning" if status_code in {400, 401, 403, 404, 409, 422} else "error"
                err_code = f"HTTP_{status_code}"
                if hidden_json:
                    err_summary = hidden_json[0]
                else:
                    err_summary = f"Запрос отклонён (HTTP {status_code})"
            elif hidden_json:
                ev_status = "error"
                err_summary, err_code = hidden_json
            elif flash_err:
                ev_status, err_summary = flash_err
                err_code = f"FLASH_{ev_status.upper()}"

            # Special login clarity
            if path.endswith("/login") and method == "POST":
                if status_code >= 400 or flash_err or hidden_json:
                    action = "Неудачная попытка входа"
                elif status_code in {301, 302, 303}:
                    action = "Вошёл в аккаунт"

            technical: dict[str, Any] = {
                "method": method,
                "route": path[:200],
                "endpoint": request.endpoint or "",
            }
            if req_payload and isinstance(req_payload, dict):
                technical["params"] = sanitize_payload(req_payload)
            if request.args:
                technical["query"] = sanitize_payload(dict(request.args))

            emit_product_event(
                action=action,
                actor_role=actor_role,
                actor_id=actor_id,
                actor_name=actor_name,
                section=section,
                target=target,
                status=ev_status,
                http_status=status_code,
                duration_ms=duration_ms,
                error_summary=err_summary,
                error_code=err_code,
                request_id=req_id,
                technical=technical,
            )
        except Exception:
            pass
        return response

    def _on_request_exception(sender, exception, **extra):
        try:
            g._oristera_exc_recorded = True
            path = request.path or "/"
            method = (request.method or "GET").upper()
            started = getattr(g, "_oristera_req_start", None)
            duration_ms = int((time.monotonic() - started) * 1000) if started is not None else None
            req_id = str(getattr(g, "_oristera_req_id", "") or "")
            actor_role, actor_id, actor_name = _resolve_actor()
            section, action, target = _describe_request(method, path, request.endpoint)
            exc_type = type(exception).__name__
            tb = "".join(traceback.format_exception(type(exception), exception, exception.__traceback__, limit=10))
            emit_product_event(
                action=action,
                actor_role=actor_role,
                actor_id=actor_id,
                actor_name=actor_name,
                section=section,
                target=target,
                status="error",
                http_status=500,
                duration_ms=duration_ms,
                error_code=exc_type[:80],
                error_summary=f"{exc_type}: {sanitize_text(exception, max_len=360)}",
                request_id=req_id,
                technical={
                    "method": method,
                    "route": path[:200],
                    "endpoint": request.endpoint or "",
                    "exception": exc_type,
                    "traceback": sanitize_text(tb, max_len=1400),
                },
            )
        except Exception:
            pass

    got_request_exception.connect(_on_request_exception, app, weak=False)

    # Lightweight client-side error intake (recursion-safe, rate-limited, no secrets)
    def _client_error_handler():
        try:
            if (request.content_length or 0) > _MAX_CLIENT_ERROR_BODY:
                return jsonify({"ok": False, "error": "payload too large"}), 413
            actor_role, actor_id, actor_name = _resolve_actor()
            rate_key = f"u:{actor_id}" if actor_id else f"ip:{request.remote_addr or 'unknown'}"
            if not _check_client_error_rate_limit(rate_key):
                return jsonify({"ok": True, "throttled": True}), 202

            data = request.get_json(silent=True) or {}
            if not isinstance(data, dict):
                return jsonify({"ok": False, "error": "invalid json"}), 400

            kind = sanitize_text(data.get("kind") or "js_error", max_len=40)
            page = sanitize_text(data.get("page") or "/", max_len=160)
            message = sanitize_text(data.get("message") or "Ошибка на стороне браузера", max_len=420)
            api_url = sanitize_text(data.get("api_url") or "", max_len=200)
            http_status = data.get("status")
            stack = sanitize_text(data.get("stack") or "", max_len=1000)

            section, _, _ = _describe_request("GET", page.split("?", 1)[0], None)
            if kind == "fetch_error":
                action = f"Тихая ошибка API в браузере ({api_url[:80]})" if api_url else "Тихая ошибка API в браузере"
                err_code = f"CLIENT_FETCH_{http_status}" if http_status else "CLIENT_FETCH_ERR"
            elif kind == "unhandledrejection":
                action = "Необработанная ошибка Promise в браузере"
                err_code = "CLIENT_PROMISE_ERR"
            else:
                action = "Ошибка JS на странице"
                err_code = "CLIENT_JS_ERR"

            emit_product_event(
                action=action,
                actor_role=actor_role,
                actor_id=actor_id,
                actor_name=actor_name,
                section=f"Страница: {section}",
                target=page,
                status="error",
                http_status=http_status if isinstance(http_status, int) else None,
                error_code=err_code,
                error_summary=message,
                request_id=str(getattr(g, "_oristera_req_id", "") or ""),
                technical={
                    "kind": kind,
                    "page": page,
                    "api_url": api_url,
                    "stack": stack,
                    "user_agent": sanitize_text(request.headers.get("User-Agent") or "", max_len=160),
                },
            )
            return jsonify({"ok": True}), 200
        except Exception:
            return jsonify({"ok": True}), 200

    app.add_url_rule(
        "/api/telemetry/client-error",
        endpoint="oristera_client_error",
        view_func=_client_error_handler,
        methods=["POST"],
    )
    # Exempt from CSRF so client errors on expired/public pages still arrive safely (rate-limited)
    try:
        from app import csrf

        csrf.exempt(_client_error_handler)
    except Exception:
        pass


def register_celery_telemetry(celery_app) -> None:
    """Attach task_failure and task_retry signals to the Celery application."""
    try:
        from celery.signals import task_failure, task_retry
    except Exception:
        return

    if getattr(celery_app, "_oristera_telemetry_attached", False):
        return
    celery_app._oristera_telemetry_attached = True

    def _on_task_failure(sender=None, task_id=None, exception=None, einfo=None, **kwargs):
        try:
            task_name = getattr(sender, "name", None) or str(sender or "unknown_task")
            human = _human_celery_task(task_name)
            exc_type = type(exception).__name__ if exception is not None else "TaskError"
            is_tg = "telegram" in task_name.lower()
            tb = str(einfo) if einfo is not None else ""
            emit_product_event(
                source="telegram_bot" if is_tg else "platform",
                action=f"Сбой фоновой задачи: {human}",
                actor_role="system",
                actor_id="celery",
                actor_name="Celery Worker",
                section="Фоновые задачи",
                target=task_name,
                status="error",
                error_code=exc_type[:80],
                error_summary=(
                    f"Превышен лимит времени задачи ({exc_type})"
                    if "SoftTimeLimit" in exc_type
                    else f"{exc_type}: {sanitize_text(exception, max_len=360)}"
                ),
                request_id=str(task_id or "")[:64],
                technical={
                    "task_name": task_name,
                    "task_id": str(task_id or ""),
                    "exception": exc_type,
                    "traceback": sanitize_text(tb, max_len=1400),
                },
            )
        except Exception:
            pass

    def _on_task_retry(sender=None, request=None, reason=None, einfo=None, **kwargs):
        try:
            task_name = getattr(sender, "name", None) or str(sender or "unknown_task")
            human = _human_celery_task(task_name)
            is_tg = "telegram" in task_name.lower()
            task_id = getattr(request, "id", "") if request is not None else ""
            emit_product_event(
                source="telegram_bot" if is_tg else "platform",
                action=f"Повтор фоновой задачи: {human}",
                actor_role="system",
                actor_id="celery",
                actor_name="Celery Worker",
                section="Фоновые задачи",
                target=task_name,
                status="warning",
                error_code="CELERY_RETRY",
                error_summary=sanitize_text(reason, max_len=360),
                request_id=str(task_id or "")[:64],
                technical={
                    "task_name": task_name,
                    "task_id": str(task_id or ""),
                },
            )
        except Exception:
            pass

    task_failure.connect(_on_task_failure, weak=False)
    task_retry.connect(_on_task_retry, weak=False)
