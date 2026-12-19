from datetime import timedelta

import pytest


def test_sandbox_dispatch_is_scoped_retries_and_respects_pause(app, monkeypatch):
    from app.models import User, UserProfile, db
    from app.telegram import delivery, sandbox_outbox
    from core.db_models import TelegramDelivery, utc_now

    for key, value in {
        'ENVIRONMENT': 'sandbox', 'TELEGRAM_ECOSYSTEM_V1_ENABLED': '1',
        'TELEGRAM_DELIVERY_DISABLED': '1', 'TELEGRAM_SANDBOX_POLLER_ENABLED': '1',
        'TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS': '10001,10002',
        'DATABASE_URL': 'postgresql://boostudy_sandbox_runtime:synthetic@sandbox-db:5432/boostudy_sandbox',
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(sandbox_outbox, '_database_identity', lambda session: ('boostudy_sandbox', 'boostudy_sandbox_runtime'))
    monkeypatch.setattr(delivery, 'is_notification_enabled_for_user', lambda *args, **kwargs: True)
    monkeypatch.setattr(delivery, '_in_quiet_hours', lambda profile: False)
    monkeypatch.setattr(delivery, 'send_telegram_message', lambda *args, **kwargs: pytest.fail('Production transport used'))
    with app.app_context():
        users = [User(username=name, role='student', is_active=True, is_qa_pool=True) for name in
                 ('oristera-telegram-qa-abcdef123456-student', 'other-qa-account', 'oristera-telegram-qa-abcdef123456-child2')]
        db.session.add_all(users)
        db.session.flush()
        for user, chat in zip(users, (10001, 10002, 10003)):
            db.session.add(UserProfile(user_id=user.id, telegram_chat_id=chat, telegram_notifications_enabled=True))
        db.session.flush()
        rows = [delivery.enqueue_delivery(user.id, 'Synthetic', kind='generic', dedupe_key=f'qa-{i}')
                for i, user in enumerate(users)]
        direct = delivery.enqueue_delivery(users[0].id, 'Direct', kind='generic', dedupe_key='qa-direct')
        direct.payload = {'text': 'Direct', 'direct_chat_id': 10002}
        db.session.commit()
        calls = []

        def send(chat, payload):
            calls.append(chat)
            return {'ok': False, 'error_code': 429, 'retry_after': 600}

        monkeypatch.setenv('TELEGRAM_KILL_SWITCH', '1')
        assert sandbox_outbox.dispatch_cycle(send, {10001, 10002}) == []
        monkeypatch.delenv('TELEGRAM_KILL_SWITCH')
        statuses = sandbox_outbox.dispatch_cycle(send, {10001, 10002})
        assert sorted(statuses) == ['cancelled', 'retry'] and calls == [10001]
        assert rows[0].status == 'retry' and rows[0].next_attempt_at >= utc_now() + timedelta(seconds=590)
        assert rows[1].status == rows[2].status == 'pending' and direct.status == 'cancelled'
        rows[0].next_attempt_at = utc_now() - timedelta(seconds=1)
        db.session.commit()
        assert sandbox_outbox.dispatch_cycle(lambda chat, payload: {'ok': True}, {10001, 10002}) == ['sent']
        assert rows[0].status == 'sent'
        with pytest.raises(RuntimeError, match='allowlist'):
            sandbox_outbox.dispatch_cycle(send, {10001})
        monkeypatch.setenv('ENVIRONMENT', 'production')
        with pytest.raises(ValueError, match='isolation'):
            sandbox_outbox.dispatch_cycle(send, {10001, 10002})
