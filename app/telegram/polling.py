"""Long-polling runner for the built-in production Telegram bot."""
from __future__ import annotations

import logging
import os
import asyncio

from telegram import Update
from telegram.error import Conflict
from telegram.ext import CallbackQueryHandler, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, filters

from app.telegram.config import get_telegram_bot_version
from app.telegram.webhook import _build_application
from wsgi import app as flask_app

logger = logging.getLogger(__name__)


def _truthy(value: str | None) -> bool:
    return (value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _drop_pending_updates() -> bool:
    """Preserve updates across normal restarts unless explicitly requested."""
    return _truthy(os.environ.get('TELEGRAM_POLLING_DROP_PENDING_UPDATES'))


def _inline_dispatcher_enabled() -> bool:
    """Keep the inline dispatcher out of production where Celery Beat owns delivery."""
    configured = os.environ.get('TELEGRAM_INLINE_DISPATCHER_ENABLED')
    if configured is not None:
        return _truthy(configured)
    environment = (os.environ.get('ENVIRONMENT') or 'local').strip().lower()
    return environment not in {'production', 'prod', 'staging', 'sandbox'}


_conflict_count = 0


async def _log_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    global _conflict_count
    if isinstance(context.error, Conflict):
        _conflict_count += 1
        logger.warning(
            'Telegram polling conflict (#%d): another getUpdates client is active! '
            'Make sure you are not sharing this bot token with another running instance (e.g. production server).',
            _conflict_count,
        )
        env = (os.environ.get('ENVIRONMENT') or 'local').strip().lower()
        if _conflict_count >= 5 and env in {'local', 'development', 'dev'}:
            logger.error(
                'CRITICAL: Local poller reached %d consecutive 409 Conflicts. '
                'Another instance (e.g. production server) is actively polling this bot token. '
                'To isolate your local Windows environment and avoid stealing production messages, '
                'create a separate test bot via @BotFather and set TELEGRAM_DEV_BOT_TOKEN in your .env.',
                _conflict_count,
            )
        return
    update_id = getattr(update, 'update_id', None)
    error_type = type(context.error).__name__
    logger.error('Telegram polling error type=%s update_id=%s', error_type, update_id)


def _register_legacy_polling_handlers(application) -> None:
    from app.telegram.handlers import (
        lesson_call_link_start, lesson_call_link_receive, lesson_call_link_cancel, LESSON_CALL_LINK_TEXT,
        lesson_hw_note_start, lesson_hw_note_receive_text, lesson_hw_note_receive_remind, lesson_hw_note_cancel,
        LESSON_HW_NOTE_TEXT, LESSON_HW_NOTE_REMIND,
        cmd_lessonnotes,
    )
    
    lesson_call_link_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(lesson_call_link_start, pattern=r'^lesson_call_link:\d+$'),
        ],
        states={
            LESSON_CALL_LINK_TEXT: [
                MessageHandler(
                    filters.TEXT & filters.ChatType.PRIVATE & ~filters.COMMAND,
                    lesson_call_link_receive,
                ),
            ],
        },
        fallbacks=[CommandHandler('cancel', lesson_call_link_cancel)],
        allow_reentry=True,
        conversation_timeout=300,
    )
    application.add_handler(lesson_call_link_conv)
    lesson_hw_note_conv = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(lesson_hw_note_start, pattern=r'^lesson_hw_note:\d+$'),
        ],
        states={
            LESSON_HW_NOTE_TEXT: [
                MessageHandler(filters.TEXT & filters.ChatType.PRIVATE & ~filters.COMMAND, lesson_hw_note_receive_text),
            ],
            LESSON_HW_NOTE_REMIND: [
                MessageHandler(filters.TEXT & filters.ChatType.PRIVATE & ~filters.COMMAND, lesson_hw_note_receive_remind),
            ],
        },
        fallbacks=[CommandHandler('cancel', lesson_hw_note_cancel)],
        allow_reentry=True,
        conversation_timeout=900,
    )
    application.add_handler(lesson_hw_note_conv)
    application.add_handler(CommandHandler('lessonnotes', cmd_lessonnotes))


def main() -> None:
    """
    Run Telegram handlers in Long Polling mode.
    Clears active webhooks before starting to ensure getUpdates is not blocked.
    """
    logging.getLogger('httpx').setLevel(logging.WARNING)
    with flask_app.app_context():
        application = _build_application(with_updater=True)
        bot_version = get_telegram_bot_version()
        if bot_version != 'v3':
            _register_legacy_polling_handlers(application)
        application.add_error_handler(_log_error)

        print("🔄 Подготавливаем Webhook для Long Polling...")
        logger.info("Clearing Telegram Webhook before long polling; queued updates are preserved.")
        
        async def _clear_webhook():
            try:
                await application.bot.delete_webhook(
                    drop_pending_updates=_drop_pending_updates()
                )
                print("✅ Webhook успешно сброшен, переходим в режим Long Polling")
                logger.info("✅ Telegram Webhook cleared successfully.")
            except Exception as e:
                print("⚠️ Не удалось сбросить Webhook; подробности скрыты.")
                logger.warning("Failed to delete Telegram webhook (error_type=%s).", type(e).__name__)

        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.create_task(_clear_webhook())
        else:
            loop.run_until_complete(_clear_webhook())

        stop_dispatcher_thread = None
        if _inline_dispatcher_enabled():
            from app.telegram.dispatcher import start_dispatcher_thread, stop_dispatcher_thread
            start_dispatcher_thread(interval=5)
            logger.info('Telegram inline dispatcher thread active alongside poller')
        else:
            logger.info('Telegram inline dispatcher disabled; Celery Beat owns delivery dispatch.')

        try:
            logger.info('Starting Telegram long-polling runner (version: %s)', bot_version)
            application.run_polling(
                allowed_updates=['message', 'callback_query'],
                drop_pending_updates=_drop_pending_updates(),
                bootstrap_retries=-1,
                close_loop=True,
            )
        finally:
            if stop_dispatcher_thread is not None:
                stop_dispatcher_thread()


if __name__ == '__main__':
    main()
