"""Non-blocking background product event emitter for ORISTERA Command Center.

Configured strictly via environment variables:
  - ORISTERA_EVENTS_URL   (default: https://72-56-239-25.sslip.io/api/events/ingest)
  - ORISTERA_EVENTS_TOKEN (if empty, telemetry is silently disabled)
  - ORISTERA_EVENTS_ENV   (production | sandbox | local; falls back to ENVIRONMENT)

Safe across Gunicorn (eventlet/sync/gthread) and Celery prefork workers via lazy
PID-checked daemon thread startup. Every internal error is swallowed silently.
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import re
import threading
import urllib.request
from datetime import datetime, timezone
from typing import Any

DEFAULT_EVENTS_URL = "https://72-56-239-25.sslip.io/api/events/ingest"
QUEUE_MAX_SIZE = 1000
BATCH_MAX_SIZE = 25
BATCH_FLUSH_INTERVAL_SEC = 1.5
HTTP_TIMEOUT_SEC = 2.0

_VALID_ROLES = {"creator", "admin", "tutor", "student", "parent", "guest", "system"}
_VALID_ENVS = {"production", "sandbox", "local"}
_VALID_SOURCES = {"platform", "telegram_bot"}
_VALID_STATUSES = {"ok", "warning", "error"}

_SENSITIVE_KEY_PARTS = (
    "password",
    "passwd",
    "token",
    "secret",
    "authorization",
    "cookie",
    "csrf",
    "api_key",
    "apikey",
    "dsn",
    "session",
    "init_data",
    "initdata",
    "private_key",
    "database_url",
    "redis_url",
)

_INLINE_SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+)[^\s\"',;]+"), r"\1[СКРЫТО]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[СКРЫТО]"),
    (re.compile(r"\b\d{8,11}:[A-Za-z0-9_\-]{25,}\b"), "[СКРЫТО:BOT_TOKEN]"),
    (re.compile(r"(?i)(postgresql|postgres|mysql|redis|rediss)://[^\s\"'<>]+"), r"\1://[СКРЫТО]"),
    (
        re.compile(
            r"(?i)(password|passwd|secret|api_key|apikey|access_token|bot_token|csrf_token|cookie|set-cookie)(\s*[:=]\s*)([^\s\"',;&]+)"
        ),
        r"\1\2[СКРЫТО]",
    ),
    (re.compile(r"(?i)(x-telegram-init-data|x-events-token)(\s*[:=]\s*)[^\s\"',;]+"), r"\1\2[СКРЫТО]"),
)

_state_lock = threading.Lock()
_worker_pid: int | None = None
_worker_thread: threading.Thread | None = None
_event_queue: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=QUEUE_MAX_SIZE)
_stats: dict[str, int] = {
    "enqueued": 0,
    "sent": 0,
    "dropped_full": 0,
    "dropped_send": 0,
    "disabled_skipped": 0,
}


def _get_events_url() -> str:
    return (os.environ.get("ORISTERA_EVENTS_URL") or "").strip() or DEFAULT_EVENTS_URL


def _get_events_token() -> str:
    return (os.environ.get("ORISTERA_EVENTS_TOKEN") or "").strip()


def _get_events_env() -> str:
    raw = (os.environ.get("ORISTERA_EVENTS_ENV") or os.environ.get("ENVIRONMENT") or "local").strip().lower()
    if raw in {"prod", "production"}:
        return "production"
    if raw in {"staging", "sandbox", "qa"}:
        return "sandbox"
    return "local"


def normalize_actor_role(raw_role: Any) -> str:
    """Normalize BooStudy / Telegram role names to the Command Center contract."""
    if raw_role is None:
        return "guest"
    role = str(raw_role).strip().lower()
    if not role:
        return "guest"
    if role == "creator":
        return "creator"
    if role in {"admin", "chief_admin", "superadmin"}:
        return "admin"
    if role in {"tutor", "teacher"}:
        return "tutor"
    if role == "student":
        return "student"
    if role == "parent":
        return "parent"
    if role == "system":
        return "system"
    # tester, chief_tester, designer, content_maker, anonymous, unknown -> guest
    return "guest"


def sanitize_text(value: Any, *, max_len: int = 500) -> str:
    try:
        s = "" if value is None else str(value)
        for pattern, repl in _INLINE_SECRET_PATTERNS:
            s = pattern.sub(repl, s)
        return s[:max_len]
    except Exception:
        return ""


def sanitize_payload(value: Any, *, _depth: int = 0) -> Any:
    """Recursively mask sensitive keys and inline secrets before enqueueing."""
    try:
        if _depth > 5:
            return "[TRUNCATED]"
        if value is None or isinstance(value, (bool, int, float)):
            return value
        if isinstance(value, str):
            return sanitize_text(value, max_len=1500)
        if isinstance(value, (list, tuple)):
            return [sanitize_payload(item, _depth=_depth + 1) for item in value[:40]]
        if isinstance(value, dict):
            cleaned: dict[str, Any] = {}
            for k, v in list(value.items())[:60]:
                ks = str(k)
                kl = ks.lower()
                if any(part in kl for part in _SENSITIVE_KEY_PARTS):
                    cleaned[ks] = "[СКРЫТО]"
                else:
                    cleaned[ks] = sanitize_payload(v, _depth=_depth + 1)
            return cleaned
        return sanitize_text(value, max_len=500)
    except Exception:
        return {}


def _flush_batch(batch: list[dict[str, Any]], *, url: str | None = None, token: str | None = None) -> bool:
    if not batch:
        return True
    tok = _get_events_token() if token is None else token
    if not tok:
        return False
    target_url = _get_events_url() if url is None else url
    try:
        body = json.dumps({"events": batch}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            target_url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Events-Token": tok,
                "User-Agent": "oristera-telemetry/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
            code = getattr(resp, "status", 200)
            if 200 <= int(code) < 300:
                _stats["sent"] += len(batch)
                return True
        _stats["dropped_send"] += len(batch)
        return False
    except Exception:
        _stats["dropped_send"] += len(batch)
        return False


def _worker_loop(my_pid: int, my_queue: "queue.Queue[dict[str, Any]]") -> None:
    while my_pid == os.getpid():
        batch: list[dict[str, Any]] = []
        try:
            first = my_queue.get(timeout=BATCH_FLUSH_INTERVAL_SEC)
            batch.append(first)
        except queue.Empty:
            continue
        except Exception:
            continue
        while len(batch) < BATCH_MAX_SIZE:
            try:
                batch.append(my_queue.get_nowait())
            except queue.Empty:
                break
            except Exception:
                break
        if batch:
            _flush_batch(batch)


def _ensure_worker_started() -> None:
    """Fork-safe lazy daemon thread start for Gunicorn / Eventlet / Celery."""
    global _worker_pid, _worker_thread, _event_queue
    current_pid = os.getpid()
    if _worker_pid == current_pid and _worker_thread is not None and _worker_thread.is_alive():
        return
    with _state_lock:
        current_pid = os.getpid()
        if _worker_pid == current_pid and _worker_thread is not None and _worker_thread.is_alive():
            return
        if _worker_pid is not None and _worker_pid != current_pid:
            # Reset inherited lock/queue state cleanly after fork()
            _event_queue = queue.Queue(maxsize=QUEUE_MAX_SIZE)
        _worker_pid = current_pid
        t = threading.Thread(
            target=_worker_loop,
            args=(current_pid, _event_queue),
            name="oristera-product-events",
            daemon=True,
        )
        t.start()
        _worker_thread = t


def _enqueue_event(
    *,
    source: str,
    action: str,
    actor_role: str = "system",
    actor_id: Any = "",
    actor_name: str = "",
    section: str = "",
    target: str = "",
    status: str = "ok",
    http_status: int | None = None,
    duration_ms: int | None = None,
    error_summary: str = "",
    error_code: str = "",
    request_id: str = "",
    technical: dict[str, Any] | None = None,
    env: str | None = None,
    ts: str | None = None,
) -> bool:
    try:
        token = _get_events_token()
        if not token:
            _stats["disabled_skipped"] += 1
            return False

        norm_source = source if source in _VALID_SOURCES else "platform"
        norm_status = status if status in _VALID_STATUSES else "ok"
        norm_role = normalize_actor_role(actor_role)
        norm_env = env if env in _VALID_ENVS else _get_events_env()

        clean_action = sanitize_text(action, max_len=300).strip()
        if not clean_action:
            return False

        safe_http = None
        if http_status is not None and not isinstance(http_status, bool):
            try:
                iv = int(http_status)
                if 100 <= iv <= 599:
                    safe_http = iv
            except (TypeError, ValueError):
                safe_http = None

        safe_dur = None
        if duration_ms is not None and not isinstance(duration_ms, bool):
            try:
                dv = int(duration_ms)
                if dv >= 0:
                    safe_dur = min(dv, 3_600_000)
            except (TypeError, ValueError):
                safe_dur = None

        event = {
            "ts": ts or datetime.now(timezone.utc).isoformat(),
            "source": norm_source,
            "env": norm_env,
            "actor_role": norm_role,
            "actor_id": sanitize_text(actor_id, max_len=120),
            "actor_name": sanitize_text(actor_name, max_len=160),
            "section": sanitize_text(section, max_len=120),
            "action": clean_action,
            "target": sanitize_text(target, max_len=240),
            "status": norm_status,
            "http_status": safe_http,
            "duration_ms": safe_dur,
            "error_summary": sanitize_text(error_summary, max_len=500),
            "error_code": sanitize_text(error_code, max_len=80),
            "request_id": sanitize_text(request_id, max_len=120),
            "technical": sanitize_payload(technical) if isinstance(technical, dict) else {},
        }

        _ensure_worker_started()
        _event_queue.put_nowait(event)
        _stats["enqueued"] += 1
        return True
    except queue.Full:
        _stats["dropped_full"] += 1
        return False
    except Exception:
        return False


def emit_product_event(
    *,
    action: str,
    actor_role: str = "system",
    actor_id: Any = "",
    actor_name: str = "",
    section: str = "",
    target: str = "",
    status: str = "ok",
    http_status: int | None = None,
    duration_ms: int | None = None,
    error_summary: str = "",
    error_code: str = "",
    request_id: str = "",
    technical: dict[str, Any] | None = None,
    env: str | None = None,
    source: str = "platform",
) -> bool:
    """Enqueue a non-blocking platform event for ORISTERA Command Center."""
    return _enqueue_event(
        source=source,
        action=action,
        actor_role=actor_role,
        actor_id=actor_id,
        actor_name=actor_name,
        section=section,
        target=target,
        status=status,
        http_status=http_status,
        duration_ms=duration_ms,
        error_summary=error_summary,
        error_code=error_code,
        request_id=request_id,
        technical=technical,
        env=env,
    )


def emit_telegram_event(
    *,
    action: str,
    actor_role: str = "system",
    actor_id: Any = "",
    actor_name: str = "",
    section: str = "ТГ-бот",
    target: str = "",
    status: str = "ok",
    http_status: int | None = None,
    duration_ms: int | None = None,
    error_summary: str = "",
    error_code: str = "",
    request_id: str = "",
    technical: dict[str, Any] | None = None,
    env: str | None = None,
) -> bool:
    """Enqueue a non-blocking Telegram bot / delivery event for Command Center."""
    return _enqueue_event(
        source="telegram_bot",
        action=action,
        actor_role=actor_role,
        actor_id=actor_id,
        actor_name=actor_name,
        section=section,
        target=target,
        status=status,
        http_status=http_status,
        duration_ms=duration_ms,
        error_summary=error_summary,
        error_code=error_code,
        request_id=request_id,
        technical=technical,
        env=env,
    )


def flush_sync(*, max_items: int = 50) -> int:
    """Drain queued events synchronously (for tests or clean process exit only)."""
    items: list[dict[str, Any]] = []
    while len(items) < max_items:
        try:
            items.append(_event_queue.get_nowait())
        except queue.Empty:
            break
        except Exception:
            break
    if not items:
        return 0
    _flush_batch(items)
    return len(items)


def get_telemetry_stats() -> dict[str, Any]:
    return {
        **_stats,
        "enabled": bool(_get_events_token()),
        "env": _get_events_env(),
        "queue_size": _event_queue.qsize(),
        "worker_pid": _worker_pid,
    }


def _drain_on_exit() -> None:
    try:
        if _worker_pid == os.getpid() and _get_events_token():
            flush_sync(max_items=50)
    except Exception:
        pass


atexit.register(_drain_on_exit)
