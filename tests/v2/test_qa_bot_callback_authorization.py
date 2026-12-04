import time
import re

import pytest


def _callback_update(chat_id, callback_data, callback_id='callback-1'):
    return {
        'callback_query': {
            'id': callback_id,
            'data': callback_data,
            'from': {'id': chat_id},
            'message': {'chat': {'id': chat_id, 'type': 'private'}},
        }
    }


def _user(db, User, *, username, role, chat_id):
    user = User(
        username=username,
        email=f'{username}@example.test',
        password_hash='test-hash',
        role=role,
        is_active=True,
        telegram_id=chat_id,
        telegram_chat_id=chat_id,
    )
    db.session.add(user)
    db.session.commit()
    return user


def test_callback_signature_binds_actor_role_and_expiry(app):
    from app.bots.qa_bot import _callback_signature, _verify_callback_signature

    with app.app_context():
        action = 'create_tester_user:12345'
        expires_at = int(time.time()) + 120
        signed = _callback_signature(action, 7001, 'tester', expires_at, 'once123')

        assert signed is not None
        assert len(signed.encode('utf-8')) <= 64
        assert _verify_callback_signature(signed, 7001, 'tester') == (action, expires_at)
        assert _verify_callback_signature(signed, 7002, 'tester') is None
        assert _verify_callback_signature(signed, 7001, 'creator') is None

        expired = _callback_signature(action, 7001, 'tester', int(time.time()) - 1, 'old123')
        assert _verify_callback_signature(expired, 7001, 'tester') is None


@pytest.mark.parametrize(
    ('role', 'expected_text'),
    [
        ('tester', 'Доступно только создателю.'),
        ('admin', 'Доступно только создателю.'),
        ('teacher', 'Доступно только создателю.'),
        ('tutor', 'Доступно только создателю.'),
        ('student', '🔒 Доступ запрещен. Необходимы права тестировщика.'),
    ],
)
def test_creator_only_callback_rechecks_current_role(app, monkeypatch, role, expected_text):
    import app.bots.qa_bot as qa_bot
    from app import db
    from app.models import User

    chat_id = 7101
    with app.app_context():
        user = _user(db, User, username=f'qa-role-{role}', role=role, chat_id=chat_id)
        signed = qa_bot._callback_signature(
            'create_tester_user:8101', user.id, role, int(time.time()) + 120, 'role123'
        )
        assert signed is not None
        monkeypatch.setattr(qa_bot, '_issue_link_challenge', lambda *_args: pytest.fail('must not create a tester'))
        result = qa_bot.process_qa_bot_update(_callback_update(chat_id, signed))
        assert result['text'] == expected_text
        assert User.query.filter_by(role='tester').count() == (1 if role == 'tester' else 0)


def test_creator_callback_replay_cannot_create_two_tester_accounts(app, monkeypatch):
    import app.bots.qa_bot as qa_bot
    from app import db
    from app.models import TelegramStartLead, User

    creator_chat_id = 7201
    target_chat_id = 8201
    with app.app_context():
        creator = _user(db, User, username='qa-callback-creator', role='creator', chat_id=creator_chat_id)
        db.session.add(TelegramStartLead(
            telegram_chat_id=target_chat_id,
            telegram_username='callback-target',
            first_name='Callback target',
        ))
        db.session.commit()

        signed = qa_bot._callback_signature(
            f'create_tester_user:{target_chat_id}',
            creator.id,
            creator.role,
            int(time.time()) + 120,
            'replay01',
        )
        assert signed is not None
        monkeypatch.setattr(qa_bot, '_issue_link_challenge', lambda *_args: True)
        monkeypatch.setattr(qa_bot, 'reply_qa_bot', lambda *_args, **_kwargs: True)
        monkeypatch.setattr(qa_bot, 'get_qa_keyboard', lambda *_args: {})

        first = qa_bot.process_qa_bot_update(_callback_update(creator_chat_id, signed, 'first'))
        second = qa_bot.process_qa_bot_update(_callback_update(creator_chat_id, signed, 'replayed'))

        assert first['status'] == 'ok'
        assert second['text'] == 'Действие уже выполнено или недоступно.'
        assert User.query.filter_by(role='tester').count() == 1


def test_unlinked_telegram_user_cannot_run_creator_callback(app):
    import app.bots.qa_bot as qa_bot
    from app.models import User

    chat_id = 7401
    with app.app_context():
        signed = qa_bot._callback_signature(
            'create_tester_user:8401', 7401, 'creator', int(time.time()) + 120, 'orphan1'
        )
        assert signed is not None
        result = qa_bot.process_qa_bot_update(_callback_update(chat_id, signed))
        assert result['text'] == '🔒 Доступ запрещен. Необходимы права тестировщика.'
        assert User.query.count() == 0


def test_telegram_link_challenge_requires_target_confirmation_and_is_single_use(app, monkeypatch):
    import app.bots.qa_bot as qa_bot
    from app import db
    from app.models import TelegramStartLead, User

    creator_chat_id = 7501
    target_chat_id = 8501
    with app.app_context():
        creator = _user(db, User, username='qa-link-creator', role='creator', chat_id=creator_chat_id)
        target = User(
            username='qa-link-target',
            email='qa-link-target@example.test',
            password_hash='test-hash',
            role='student',
            is_active=True,
        )
        lead = TelegramStartLead(telegram_chat_id=target_chat_id, telegram_username='target')
        db.session.add_all([target, lead])
        db.session.commit()
        db.session.refresh(target)

        signed = qa_bot._callback_signature(
            f'do_bind:{target.id}:{target_chat_id}',
            creator.id,
            creator.role,
            int(time.time()) + 120,
            'link001',
        )
        assert signed is not None
        sent = []
        monkeypatch.setattr(
            qa_bot,
            'reply_qa_bot',
            lambda chat_id, message, reply_markup=None: sent.append((chat_id, message)) or True,
        )
        monkeypatch.setattr(qa_bot, 'get_qa_keyboard', lambda *_args: {})

        qa_bot.process_qa_bot_update(_callback_update(creator_chat_id, signed))
        assert target.telegram_id is None
        assert target.telegram_chat_id is None
        assert lead.link_target_user_id == target.id
        assert lead.link_challenge_hash

        challenge_message = next(message for chat_id, message in sent if chat_id == target_chat_id)
        match = re.search(r'/confirm_link\s+([A-Za-z0-9_-]+)', challenge_message)
        assert match is not None
        code = match.group(1)

        qa_bot.process_qa_bot_update({
            'message': {
                'chat': {'id': target_chat_id + 1, 'type': 'private'},
                'from': {'id': target_chat_id + 1},
                'text': f'/confirm_link {code}',
            }
        })
        assert target.telegram_chat_id is None

        confirm_update = {
            'message': {
                'chat': {'id': target_chat_id, 'type': 'private'},
                'from': {'id': target_chat_id},
                'text': f'/confirm_link {code}',
            }
        }
        qa_bot.process_qa_bot_update(confirm_update)
        assert target.telegram_id == target_chat_id
        assert target.telegram_chat_id == target_chat_id
        assert lead.link_challenge_hash is None

        qa_bot.process_qa_bot_update(confirm_update)
        assert target.telegram_chat_id == target_chat_id


def test_callback_use_store_failure_denies_side_effect(app, monkeypatch):
    import app.bots.qa_bot as qa_bot
    from app import db
    from app.models import User

    chat_id = 7301
    with app.app_context():
        creator = _user(db, User, username='qa-store-failure-creator', role='creator', chat_id=chat_id)
        signed = qa_bot._callback_signature(
            'create_tester_user:8301', creator.id, creator.role, int(time.time()) + 120, 'fail123'
        )
        assert signed is not None
        monkeypatch.setattr(qa_bot, '_consume_callback', lambda *_args: False)
        monkeypatch.setattr(qa_bot, '_issue_link_challenge', lambda *_args: pytest.fail('must fail closed'))
        result = qa_bot.process_qa_bot_update(_callback_update(chat_id, signed))
        assert result['text'] == 'Действие уже выполнено или недоступно.'
        assert User.query.filter_by(role='tester').count() == 0
