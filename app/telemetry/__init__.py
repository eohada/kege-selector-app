"""Reusable non-blocking product & Telegram event telemetry for BooStudy / ORISTERA.

Zero impact on request latency, safe across Gunicorn/Eventlet and Celery forks,
strictly masks secrets before enqueueing.
"""

from app.telemetry.product_events import (
    DEFAULT_EVENTS_URL,
    emit_product_event,
    emit_telegram_event,
    flush_sync,
    get_telemetry_stats,
    normalize_actor_role,
    sanitize_payload,
    sanitize_text,
)
from app.telemetry.telegram_events_bridge import (
    create_aiogram_audit_middleware,
    record_aiogram_event,
)

__all__ = [
    "DEFAULT_EVENTS_URL",
    "create_aiogram_audit_middleware",
    "emit_product_event",
    "emit_telegram_event",
    "flush_sync",
    "get_telemetry_stats",
    "normalize_actor_role",
    "record_aiogram_event",
    "sanitize_payload",
    "sanitize_text",
]
