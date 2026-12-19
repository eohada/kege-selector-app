#!/usr/bin/env python3
"""Run the educational test bot only after separate Sandbox identity qualification."""
import asyncio
import hashlib
import logging
import os
import re
import signal
import sys

from scripts.ops import sandbox_baseline_worker as baseline


def validate(env):
    if env.get('TELEGRAM_SANDBOX_POLLER_ENABLED') != '1' or env.get('TELEGRAM_BOT_VERSION') != 'v3':
        raise ValueError('Sandbox Poller is disabled')
    if env.get('TELEGRAM_PROXY_URL') != 'http://oristera-telegram-egress:3128':
        raise ValueError('The restricted Sandbox Telegram proxy is required')
    if not baseline.telegram_enabled(env):
        raise ValueError('Sandbox workspace is disabled')
    token = env.get('TELEGRAM_BOT_TOKEN', '')
    if not re.fullmatch(r'[0-9]{5,16}:[A-Za-z0-9_-]{30,80}', token):
        raise ValueError('Invalid test bot credential')
    test_id, production_id = env.get('TELEGRAM_SANDBOX_BOT_ID', ''), env.get('TELEGRAM_PRODUCTION_BOT_ID', '')
    if not all(re.fullmatch(r'[1-9][0-9]{4,15}', value) for value in (test_id, production_id)):
        raise ValueError('Approved bot identities are required')
    if test_id == production_id or token.partition(':')[0] != test_id:
        raise ValueError('Bot identities are not isolated')
    username = env.get('TELEGRAM_BOT_USERNAME', '')
    if not re.fullmatch(r'(?=.{5,32}\Z)[A-Za-z][A-Za-z0-9_]*[Bb][Oo][Tt]', username):
        raise ValueError('Invalid test bot username')
    raw_ids = env.get('TELEGRAM_MINI_APP_ALLOWLIST_CHAT_IDS', '').split(',')
    if not raw_ids or len(raw_ids) != len(set(raw_ids)) or any(
            not re.fullmatch(r'[1-9][0-9]{0,18}', item) or int(item) > 2**63 - 1 for item in raw_ids):
        raise ValueError('Invalid test user allowlist')
    # Reuse the Worker boundary without passing a real credential to a Worker.
    baseline.validate({**env, 'TELEGRAM_BOT_TOKEN': baseline.PLACEHOLDER_TOKEN})
    return int(test_id), username.casefold(), frozenset(map(int, raw_ids))


def allowed_update(update, allowed_ids):
    user, chat = update.effective_user, update.effective_chat
    return bool(user and chat and chat.type == 'private' and user.id == chat.id and user.id in allowed_ids)


def synthetic_identity(chat_id):
    from app.models import User, UserProfile, db

    # The Poller has a long-lived Flask context. Reload permissions for every update.
    db.session.remove()
    try:
        return (db.session.query(User.id).join(UserProfile, UserProfile.user_id == User.id)
                .filter(UserProfile.telegram_chat_id == chat_id, User.is_active.is_(True),
                        User.is_qa_pool.is_(True), User.username.startswith('oristera-telegram-qa-')).first() is not None)
    finally:
        db.session.remove()


async def verify_remote_identity(bot, test_id, username):
    identity = await bot.get_me()
    if identity.id != test_id or (identity.username or '').casefold() != username:
        raise RuntimeError('Test bot identity mismatch')
    webhook = await bot.get_webhook_info()
    if webhook.url:
        raise RuntimeError('An existing webhook prevents polling')


async def poll_updates(application, connection, stop):
    from sqlalchemy import text
    from telegram.error import Conflict, NetworkError

    offset = None
    failures = 0
    while not stop.is_set():
        connection.execute(text('SELECT 1'))
        connection.commit()
        try:
            updates = await application.bot.get_updates(offset=offset, timeout=5, read_timeout=10,
                                                        allowed_updates=['message', 'callback_query'])
        except Conflict:
            raise RuntimeError('Another Poller or webhook is active') from None
        except NetworkError:
            failures += 1
            if failures >= 5:
                raise RuntimeError('Telegram polling failed repeatedly') from None
            try:
                await asyncio.wait_for(stop.wait(), timeout=min(2**failures, 10))
            except asyncio.TimeoutError:
                pass
            continue
        failures = 0
        for update in updates:
            if stop.is_set():
                break
            await application.process_update(update)
            offset = update.update_id + 1


async def serve(env):
    from sqlalchemy import create_engine, text
    from telegram import Update
    from telegram.error import Conflict
    from telegram.ext import ApplicationHandlerStop, TypeHandler
    from app.telegram.webhook import _build_application

    test_id, username, allowed_ids = validate(env)
    lock_key = int.from_bytes(hashlib.sha256(f'sandbox-telegram-poller:{test_id}'.encode()).digest()[:8],
                              'big', signed=True)
    engine = create_engine(env['DATABASE_URL'], connect_args={'connect_timeout': 3,
                           'options': '-c statement_timeout=3000'})
    connection = application = None
    initialized = locked = False
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stop.set)
    try:
        connection = engine.connect()
        locked = bool(connection.execute(text('SELECT pg_try_advisory_lock(:key)'), {'key': lock_key}).scalar_one())
        connection.commit()
        if not locked:
            raise RuntimeError('Another Sandbox Poller holds the lock')
        application = _build_application(token=env['TELEGRAM_BOT_TOKEN'], with_updater=False, proxy_updates=True)

        async def guard(update, context):
            if not allowed_update(update, allowed_ids):
                raise ApplicationHandlerStop()
            if not synthetic_identity(update.effective_user.id):
                raise ApplicationHandlerStop()

        async def on_error(update, context):
            if isinstance(context.error, Conflict):
                stop.set()
            else:
                logging.getLogger(__name__).warning('Sandbox update failed (%s)', type(context.error).__name__)

        application.add_handler(TypeHandler(Update, guard), group=-100)
        application.add_error_handler(on_error)
        await application.initialize()
        initialized = True
        await verify_remote_identity(application.bot, test_id, username)
        await application.start()
        await poll_updates(application, connection, stop)
    finally:
        try:
            try:
                if application and application.running:
                    await application.stop()
            finally:
                if initialized:
                    await application.shutdown()
        finally:
            try:
                if connection is not None:
                    try:
                        if locked and not connection.invalidated:
                            connection.execute(text('SELECT pg_advisory_unlock(:key)'), {'key': lock_key})
                            connection.commit()
                    finally:
                        connection.close()
            finally:
                engine.dispose()
                for signum in (signal.SIGINT, signal.SIGTERM):
                    loop.remove_signal_handler(signum)


def main():
    for name in ('httpx', 'httpcore', 'telegram'):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        validate(os.environ)
        os.environ['PYTHON_DOTENV_DISABLED'] = '1'
        os.environ['BOOSTUDY_SKIP_DATABASE_BOOTSTRAP'] = '1'
        os.environ['DISABLE_BACKGROUND_WORKERS'] = '1'
        from app import create_app
        app = create_app()
        with app.app_context():
            asyncio.run(serve(os.environ))
    except Exception as error:
        print('Sandbox Poller stopped: ' + type(error).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
