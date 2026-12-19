"""Transactional receipts for confirmed Telegram commands."""
from __future__ import annotations

import hashlib
import json
import re

from sqlalchemy import text

from app.models import AuditLog, db
from app.utils.timezone import utc_now


class TelegramCommandReceipt(db.Model):
    __tablename__ = 'telegram_command_receipts'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False)
    key = db.Column(db.String(80), nullable=False)
    fingerprint = db.Column(db.String(64), nullable=False)
    action = db.Column(db.String(48), nullable=False)
    result = db.Column(db.JSON, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    __table_args__ = (db.UniqueConstraint('user_id', 'key', name='uq_telegram_command_user_key'),)


def execute_once(user, role, action, data, handler):
    """The handler must leave the transaction open; receipt and effects commit together."""
    try:
        return _execute_once(user, role, action, data, handler)
    except Exception:
        db.session.rollback()
        raise


def _execute_once(user, role, action, data, handler):
    from app.telegram.workspace import WorkspaceError

    key = data.get('idempotency_key')
    if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', key):
        raise WorkspaceError('idempotency_key_required', 400)
    if data.get('confirmed') is not True:
        raise WorkspaceError('confirmation_required', 400)
    payload = {k: v for k, v in data.items() if k != 'idempotency_key'}
    encoded = json.dumps([role, action, payload], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    fingerprint = hashlib.sha256(encoded.encode()).hexdigest()
    # Serialize only Telegram commands for this actor, without locking domain rows
    # in an order different from the website's scheduling locks.
    if db.session.get_bind().dialect.name == 'postgresql':
        lock = int.from_bytes(hashlib.sha256(f'tg-command:{user.id}'.encode()).digest()[:8], 'big', signed=True)
        db.session.execute(text('SELECT pg_advisory_xact_lock(:lock)'), {'lock': lock})
    existing = TelegramCommandReceipt.query.filter_by(user_id=user.id, key=key).first()
    if existing:
        if existing.fingerprint != fingerprint:
            raise WorkspaceError('idempotency_conflict', 409)
        return {**existing.result, 'replay': True}
    result = handler()
    db.session.add(TelegramCommandReceipt(user_id=user.id, key=key, fingerprint=fingerprint,
                                         action=action, result=result))
    db.session.add(AuditLog(user_id=user.id, action='telegram_' + action.replace('.', '_'),
                            entity='TelegramCommand', entity_id=result.get('id'), status='success'))
    db.session.commit()
    return {**result, 'replay': False}
