"""Read-only aggregated Telegram monitoring endpoint for ORISTERA Command Center.

Implements TELEGRAM_MONITORING_CONTRACT.md:
- Auth via TELEGRAM_MONITOR_TOKEN (Bearer or X-Telegram-Monitor-Token) using hmac.compare_digest.
- Returns 403 Forbidden if token is missing or invalid.
- Never exposes chat_id, bot tokens, names, phones, or message texts.
"""
from __future__ import annotations

import hmac
import os
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request
from sqlalchemy import func

telegram_observability_bp = Blueprint('telegram_observability', __name__)


def _extract_token() -> str:
    auth = (request.headers.get('Authorization') or '').strip()
    if auth.lower().startswith('bearer '):
        return auth[7:].strip()
    return (request.headers.get('X-Telegram-Monitor-Token') or '').strip()


def _authorized() -> bool:
    expected = (os.getenv('TELEGRAM_MONITOR_TOKEN') or '').strip()
    provided = _extract_token()
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


@telegram_observability_bp.route('/internal/observability/telegram/summary', methods=['GET'])
def telegram_observability_summary():
    if not _authorized():
        return jsonify({'ok': False, 'error': 'forbidden'}), 403

    from core.db_models import TelegramDelivery, UserProfile, db
    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)

    counts_raw = (
        db.session.query(TelegramDelivery.status, func.count(TelegramDelivery.delivery_id))
        .group_by(TelegramDelivery.status)
        .all()
    )
    queue_counts = {str(s or 'unknown'): int(c) for s, c in counts_raw}

    sent_24h = int(
        db.session.query(func.count(TelegramDelivery.delivery_id))
        .filter(TelegramDelivery.status == 'sent', TelegramDelivery.sent_at >= since_24h)
        .scalar() or 0
    )
    failed_24h = int(
        db.session.query(func.count(TelegramDelivery.delivery_id))
        .filter(TelegramDelivery.status == 'failed', TelegramDelivery.last_attempt_at >= since_24h)
        .scalar() or 0
    )
    retried_24h = int(
        db.session.query(func.count(TelegramDelivery.delivery_id))
        .filter(TelegramDelivery.attempt_count > 1, TelegramDelivery.last_attempt_at >= since_24h)
        .scalar() or 0
    )
    linked_accounts = int(
        db.session.query(func.count(UserProfile.profile_id))
        .filter(UserProfile.telegram_chat_id.isnot(None))
        .scalar() or 0
    )

    last_delivery = (
        db.session.query(func.max(TelegramDelivery.last_attempt_at)).scalar()
    )
    last_tick_at = last_delivery.replace(tzinfo=timezone.utc).isoformat().replace('+00:00', 'Z') if last_delivery else None
    health = 'HEALTHY' if failed_24h < 10 and queue_counts.get('failed', 0) < 50 else 'DEGRADED'

    return jsonify({
        'schema_version': 1,
        'observed_at': now.isoformat().replace('+00:00', 'Z'),
        'status': health,
        'bot_revision': os.getenv('BUILD_SHA', '')[:8] or 'local',
        'polling_or_webhook': {
            'mode': 'polling',
            'last_update_at': last_tick_at,
            'lag_seconds': None,
        },
        'queue': {
            'pending': queue_counts.get('pending', 0),
            'processing': queue_counts.get('processing', 0),
            'retry': queue_counts.get('retry', 0),
            'sent': queue_counts.get('sent', 0),
            'failed': queue_counts.get('failed', 0),
        },
        'linked_accounts': linked_accounts,
        'delivery_24h': {
            'sent': sent_24h,
            'failed': failed_24h,
            'retried': retried_24h,
            'avg_latency_ms': None,
        },
        'mini_app': {
            'enabled': os.getenv('TELEGRAM_MINI_APP_ENABLED', '1') not in {'0', 'false', 'False'},
        },
        'schedules': {
            'lesson_reminders_enabled': os.getenv('TELEGRAM_LESSON_REMINDERS_DISABLED', '').lower() not in {'1', 'true', 'yes', 'on'},
            'homework_deadlines_enabled': os.getenv('TELEGRAM_DEADLINES_DISABLED', '').lower() not in {'1', 'true', 'yes', 'on'},
            'last_tick_at': last_tick_at,
        },
    })
