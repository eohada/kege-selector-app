"""Append-only audit records for privileged Administration Core actions."""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone

from flask import request, session
from flask_login import current_user

from app.models import AuditLog, db
from core.db_models import moscow_now


_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{1,100}$')


def record_admin_action(
    *,
    action: str,
    entity: str,
    entity_id: int | None,
    reason: str,
    status: str = 'success',
    details: dict | None = None,
) -> AuditLog:
    """Append an audit row without recording request bodies or credentials."""
    effective_id = current_user.id if getattr(current_user, 'is_authenticated', False) else None
    initiator_id = session.get('impersonator_id') or effective_id
    incoming_request_id = request.headers.get('X-Request-ID', '').strip()
    request_id = incoming_request_id if _REQUEST_ID_RE.fullmatch(incoming_request_id) else secrets.token_hex(16)
    initiated_by_service = initiator_id is None
    metadata = {
        'event_id': secrets.token_hex(16),
        'timestamp_utc': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'initiator_user_id': initiator_id,
        'effective_user_id': effective_id,
        'request_id': request_id,
        'reason': reason[:300],
        'details': details or {},
    }
    row = AuditLog(
        timestamp=moscow_now(),
        user_id=initiator_id,
        tester_name='remote_admin_service' if initiated_by_service else None,
        action=action[:50],
        entity=entity[:50],
        entity_id=entity_id,
        status=status[:20],
        meta_data=json.dumps(metadata, ensure_ascii=False, separators=(',', ':')),
        ip_address=request.remote_addr,
        method=request.method[:10],
        url=request.path[:500],
    )
    db.session.add(row)
    return row
