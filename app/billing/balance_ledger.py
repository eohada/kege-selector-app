"""Centralized helper for recording student lesson balance transactions."""
from __future__ import annotations

import logging
from typing import Optional

from core.db_models import BalanceTransaction, db, utc_now

logger = logging.getLogger(__name__)

VALID_KINDS = {'topup', 'lesson_deduction', 'manual_adjust', 'refund'}


def record_balance_transaction(
    student_id: int,
    *,
    delta: int,
    balance_after: int,
    reason: str = '',
    kind: str = 'manual_adjust',
    lesson_id: Optional[int] = None,
    actor_user_id: Optional[int] = None,
) -> Optional[BalanceTransaction]:
    """Append a row to balance_transactions inside the active session.

    Uses a nested savepoint so environments where the table has not yet been
    synced cannot fail the parent business transaction.
    """
    if not student_id:
        return None
    norm_kind = kind if kind in VALID_KINDS else 'manual_adjust'
    clean_reason = (reason or '').strip()[:255]
    try:
        with db.session.begin_nested():
            row = BalanceTransaction(
                student_id=int(student_id),
                delta=int(delta),
                balance_after=int(balance_after),
                reason=clean_reason,
                kind=norm_kind,
                lesson_id=int(lesson_id) if lesson_id is not None else None,
                actor_user_id=int(actor_user_id) if actor_user_id is not None else None,
                created_at=utc_now(),
            )
            db.session.add(row)
            db.session.flush()
            return row
    except Exception as exc:
        logger.warning('Could not record BalanceTransaction for student_id=%s: %s', student_id, exc)
        return None
