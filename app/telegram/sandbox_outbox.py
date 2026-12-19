"""Dispatch only seeded QA outbox records through the verified Sandbox bot."""
import os

from app.models import User, UserProfile, db
from app.telegram import sandbox_scope
from app.telegram.sandbox_qa_seed import _database_identity, _environment_guard
from app.telegram.delivery import claim_due_deliveries, deliver_sandbox_one, recover_stale_processing


def dispatch_cycle(sender, allowed_ids):
    _environment_guard(os.environ)
    if (not sandbox_scope.enabled() or os.environ.get('TELEGRAM_DELIVERY_DISABLED') != '1'
            or os.environ.get('TELEGRAM_SANDBOX_POLLER_ENABLED') != '1'):
        raise RuntimeError('Sandbox outbox is disabled')
    if _database_identity(db.session) != ('boostudy_sandbox', 'boostudy_sandbox_runtime'):
        raise RuntimeError('Unexpected Sandbox database')
    raw = os.environ.get('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '').split(',')
    if (not raw or any(not item.isascii() or not item.isdigit() or len(item) > 19 for item in raw)
            or frozenset(map(int, raw)) != frozenset(allowed_ids)):
        raise RuntimeError('Sandbox outbox allowlist differs')
    users = (db.session.query(User.id).join(UserProfile, UserProfile.user_id == User.id)
             .filter(User.id.in_(sandbox_scope.users()), User.is_active.is_(True),
                     UserProfile.telegram_chat_id.in_(allowed_ids)).all())
    user_ids = [row[0] for row in users]
    recover_stale_processing(user_ids=user_ids)
    claimed = claim_due_deliveries(limit=5, user_ids=user_ids)
    return [deliver_sandbox_one(identity, sender, allowed_ids)['status'] for identity in claimed]
