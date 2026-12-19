import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from telegram.error import Conflict
from telegram.ext import ApplicationHandlerStop

from scripts.ops import sandbox_telegram_poller as poller


@pytest.fixture
def env():
    return {
        'ENVIRONMENT': 'sandbox', 'TELEGRAM_DELIVERY_DISABLED': '1',
        'TELEGRAM_PROXY_URL': 'http://oristera-telegram-egress:3128',
        'TELEGRAM_ECOSYSTEM_V1_ENABLED': '1', 'TELEGRAM_SANDBOX_POLLER_ENABLED': '1',
        'TELEGRAM_BOT_VERSION': 'v3', 'TELEGRAM_BOT_TOKEN': '123456789:' + 'A' * 35,
        'TELEGRAM_BOT_USERNAME': 'OristeraTestBot', 'TELEGRAM_SANDBOX_BOT_ID': '123456789',
        'TELEGRAM_PRODUCTION_BOT_ID': '987654321', 'TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS': '12345,67890',
        'DATABASE_URL': 'postgresql://boostudy_sandbox_runtime:synthetic@sandbox-db:5432/boostudy_sandbox',
        'REDIS_URL': 'redis://:synthetic@redis-sandbox-ra092:6379/0',
        'SOCKETIO_MESSAGE_QUEUE': 'redis://:synthetic@redis-sandbox-ra092:6379/0',
        'CELERY_BROKER_URL': 'redis://:synthetic@redis-sandbox-ra092:6379/1',
        'CELERY_RESULT_BACKEND': 'redis://:synthetic@redis-sandbox-ra092:6379/2',
        'A05_BOARD_PERSIST_BROKER_URL': 'redis://:synthetic@redis-sandbox-ra092:6379/1',
    }


def test_poller_rejects_production_and_unqualified_configuration(env):
    assert poller.validate(env) == (123456789, 'oristeratestbot', frozenset({12345, 67890}))
    for key, value in (
        ('TELEGRAM_SANDBOX_POLLER_ENABLED', '0'), ('TELEGRAM_PRODUCTION_BOT_ID', '123456789'),
        ('TELEGRAM_SANDBOX_BOT_ID', '111111111'), ('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', ''),
        ('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '12345,12345'), ('TELEGRAM_DELIVERY_DISABLED', '0'),
        ('DATABASE_URL', 'postgresql://boostudy_sandbox_runtime:x@other/boostudy_sandbox'),
        ('MAIN_BOT_TOKEN', 'another-token'),
        ('TELEGRAM_PROXY_URL', ''), ('TELEGRAM_PROXY_URL', 'http://other:3128'),
    ):
        with pytest.raises((ValueError, RuntimeError)):
            poller.validate({**env, key: value})


def test_only_allowlisted_private_updates_are_processed():
    def update(user_id, chat_id, kind):
        return SimpleNamespace(effective_user=SimpleNamespace(id=user_id),
                               effective_chat=SimpleNamespace(id=chat_id, type=kind))

    assert poller.allowed_update(update(12345, 12345, 'private'), {12345})
    assert not poller.allowed_update(update(12345, 12345, 'group'), {12345})
    assert not poller.allowed_update(update(12345, 67890, 'private'), {12345})
    assert not poller.allowed_update(update(67890, 67890, 'private'), {12345})
    assert not poller.allowed_update(SimpleNamespace(effective_user=None, effective_chat=None), {12345})


def test_remote_identity_and_existing_webhook_are_checked_without_mutation():
    bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=1, username='TestBot')),
                          get_webhook_info=AsyncMock(return_value=SimpleNamespace(url='')))
    asyncio.run(poller.verify_remote_identity(bot, 1, 'testbot'))
    bot.get_webhook_info.reset_mock()
    with pytest.raises(RuntimeError, match='identity mismatch'):
        asyncio.run(poller.verify_remote_identity(bot, 2, 'testbot'))
    bot.get_webhook_info.assert_not_awaited()
    bot.get_webhook_info.return_value.url = 'https://example.invalid/webhook'
    with pytest.raises(RuntimeError, match='existing webhook'):
        asyncio.run(poller.verify_remote_identity(bot, 1, 'testbot'))


def test_sandbox_sender_sanitizes_errors_and_restricts_attachments():
    from telegram.error import NetworkError, RetryAfter

    bot = SimpleNamespace(send_message=AsyncMock(), send_photo=AsyncMock())
    assert asyncio.run(poller.send_sandbox_message(bot, 12345, {'text': 'Synthetic'})) == {'ok': True}
    bot.send_message.assert_awaited_once()
    bot.send_message.side_effect = RetryAfter(600)
    result = asyncio.run(poller.send_sandbox_message(bot, 12345, {'text': 'Synthetic'}))
    assert result['error_code'] == 429 and result['retry_after'] == 600
    bot.send_message.side_effect = NetworkError('sensitive transport details')
    result = asyncio.run(poller.send_sandbox_message(bot, 12345, {'text': 'Synthetic'}))
    assert result == {'ok': False, 'error_code': 503, 'description': 'Sandbox transport unavailable'}
    result = asyncio.run(poller.send_sandbox_message(bot, 12345, {'photo_url': 'https://other.invalid/private'}))
    assert result['error_code'] == 400
    bot.send_photo.assert_not_awaited()


def test_global_delivery_disable_blocks_legacy_transports(monkeypatch):
    from app.telegram.config import is_delivery_permitted
    from app.telegram.notifications import _tg_post, send_telegram_message

    monkeypatch.setenv('ENVIRONMENT', 'production')
    monkeypatch.setenv('TELEGRAM_DELIVERY_DISABLED', '1')
    monkeypatch.setattr('urllib.request.build_opener', lambda *args: pytest.fail('Network used'))
    assert not is_delivery_permitted(12345)
    assert not _tg_post('sendMessage', {'chat_id': 12345})['ok']
    assert not send_telegram_message(12345, 'Synthetic')['ok']


def test_poller_reports_ready_only_after_a_successful_poll():
    async def run():
        stop = asyncio.Event()
        calls = []
        connection = SimpleNamespace(execute=lambda *args: None, commit=lambda: None)
        app = SimpleNamespace(bot=SimpleNamespace(get_updates=AsyncMock(return_value=[])))
        def ready():
            calls.append('ready')
            stop.set()
        await poller.poll_updates(app, connection, stop, ready)
        assert calls == ['ready']
        app.bot.get_updates.assert_awaited_once()
    asyncio.run(run())


def test_outbox_loop_uses_verified_bot_and_stops_cleanly(monkeypatch):
    from contextlib import nullcontext
    from app.telegram import sandbox_outbox

    async def run():
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        bot = SimpleNamespace(send_message=AsyncMock())
        def dispatch(sender, allowed):
            assert allowed == {12345}
            result = sender(12345, {'text': 'Synthetic'})
            loop.call_soon_threadsafe(stop.set)
            return result
        monkeypatch.setattr(sandbox_outbox, 'dispatch_cycle', dispatch)
        app = SimpleNamespace(app_context=lambda: nullcontext())
        await asyncio.wait_for(poller.outbox_loop(bot, app, {12345}, stop), timeout=5)
        bot.send_message.assert_awaited_once()
    asyncio.run(run())


def test_poller_lifecycle_stops_on_conflict_and_releases_lock(env, monkeypatch):
    import sqlalchemy
    import app.telegram.webhook as webhook

    events = []

    class Connection:
        invalidated = False

        def execute(self, statement, params=None):
            events.append(str(statement))
            return SimpleNamespace(scalar_one=lambda: True)

        def commit(self): pass
        def close(self): events.append('close')

    engine = SimpleNamespace(connect=lambda: Connection(), dispose=lambda: events.append('dispose'))
    monkeypatch.setattr(sqlalchemy, 'create_engine', lambda *args, **kwargs: engine)
    monkeypatch.setattr(asyncio.SelectorEventLoop, 'add_signal_handler', lambda *args: None)
    monkeypatch.setattr(asyncio.SelectorEventLoop, 'remove_signal_handler', lambda *args: None)
    user = SimpleNamespace(is_qa_pool=True)
    monkeypatch.setattr(poller, 'synthetic_identity', lambda chat_id: user.is_qa_pool)

    class Application:
        running = False

        def __init__(self):
            self.bot = SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(
                id=123456789, username='OristeraTestBot')),
                get_webhook_info=AsyncMock(return_value=SimpleNamespace(url='')), get_updates=self.get_updates)

        def add_handler(self, handler, group):
            assert group == -100
            self.guard = handler.callback

        def add_error_handler(self, handler): self.on_error = handler
        async def initialize(self): events.append('initialize')
        async def start(self): self.running = True
        async def stop(self): self.running = False; events.append('stop')
        async def shutdown(self): events.append('shutdown')

        async def get_updates(self, **kwargs):
            assert kwargs['offset'] is None and kwargs['allowed_updates'] == ['message', 'callback_query']
            foreign = SimpleNamespace(effective_user=None, effective_chat=None)
            with pytest.raises(ApplicationHandlerStop):
                await self.guard(foreign, None)
            allowed = SimpleNamespace(effective_user=SimpleNamespace(id=12345),
                                      effective_chat=SimpleNamespace(id=12345, type='private'))
            await self.guard(allowed, None)
            user.is_qa_pool = False
            with pytest.raises(ApplicationHandlerStop):
                await self.guard(allowed, None)
            await self.on_error(None, SimpleNamespace(error=Conflict('another poller')))
            return []

    app = Application()
    monkeypatch.setattr(webhook, '_build_application', lambda **kwargs: app)
    async def no_outbox(bot, flask_app, allowed_ids, stop):
        await stop.wait()
    monkeypatch.setattr(poller, 'outbox_loop', no_outbox)
    asyncio.run(poller.serve(env, object()))
    assert events[0] == 'SELECT pg_try_advisory_lock(:key)'
    assert events[-3:] == ['SELECT pg_advisory_unlock(:key)', 'close', 'dispose']
    assert events.index('stop') < events.index('shutdown')


def test_polling_advances_offset_and_stops_on_conflict():
    async def run():
        stop, offsets, processed = asyncio.Event(), [], []

        async def get_updates(**kwargs):
            offsets.append(kwargs['offset'])
            if len(offsets) == 1:
                return [SimpleNamespace(update_id=40), SimpleNamespace(update_id=41)]
            raise Conflict('another poller')

        async def process_update(update):
            processed.append(update.update_id)

        app = SimpleNamespace(bot=SimpleNamespace(get_updates=get_updates), process_update=process_update)
        connection = SimpleNamespace(execute=lambda *args: None, commit=lambda: None)
        with pytest.raises(RuntimeError, match='Another Poller'):
            await poller.poll_updates(app, connection, stop)
        assert offsets == [None, 42] and processed == [40, 41]

    asyncio.run(run())
