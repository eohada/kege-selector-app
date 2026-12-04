"""Fail-closed, database-backed consumption for short-lived signed actions."""

import hashlib
import logging

from sqlalchemy.exc import IntegrityError

from core.db_models import OneTimeSecurityTokenUse, db
from app.utils.timezone import utc_now


logger = logging.getLogger(__name__)


def consume_one_time_token(
    token: str,
    *,
    purpose: str,
    expires_at: int,
    actor_user_id: int,
    actor_role: str | None = None,
) -> bool:
    """Record a token once across workers; return False for reuse or DB failure."""
    if (
        not isinstance(token, str)
        or not token
        or not isinstance(purpose, str)
        or not purpose
        or len(purpose) > 40
        or not isinstance(expires_at, int)
        or isinstance(expires_at, bool)
        or expires_at <= int(utc_now().timestamp())
        or not isinstance(actor_user_id, int)
        or isinstance(actor_user_id, bool)
        or actor_user_id <= 0
    ):
        return False

    token_hash = hashlib.sha256(f'{purpose}:{token}'.encode('utf-8')).hexdigest()
    now = int(utc_now().timestamp())
    try:
        OneTimeSecurityTokenUse.query.filter(OneTimeSecurityTokenUse.expires_at <= now).delete(
            synchronize_session=False
        )
        db.session.add(OneTimeSecurityTokenUse(
            token_hash=token_hash,
            purpose=purpose,
            actor_user_id=actor_user_id,
            actor_role=(actor_role or '').lower()[:32] or None,
            expires_at=expires_at,
            consumed_at=utc_now(),
        ))
        db.session.commit()
        return True
    except IntegrityError:
        db.session.rollback()
        return False
    except Exception as exc:
        db.session.rollback()
        logger.warning('One-time token use could not be persisted (%s)', type(exc).__name__)
        return False
