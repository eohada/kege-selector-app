"""Handler registration for BooStudy Bot V3."""
from __future__ import annotations

import functools
import logging
from telegram import Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ConversationHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from app.telegram.v3.router import (
    handle_cancel_command,
    handle_help_command,
    handle_menu_command,
    handle_role_command,
    handle_settings_command,
    handle_start_command,
    handle_text_message,
    handle_unlink_command,
    handle_v3_callback,
)

logger = logging.getLogger(__name__)


async def handle_link_command_alias(update, context):
    """Alias for /link: allows manual /link BS-XXXXXX code submission."""
    chat_id = update.effective_chat.id
    if not context.args:
        await update.message.reply_text(
            "ℹ️ <b>Привязка аккаунта BooStudy</b>\n\n"
            "Использование: <code>/link BS-XXXXXX</code>\n"
            "Где BS-XXXXXX — 6-значный код из вашего профиля на сайте.",
            parse_mode="HTML",
        )
        return
    await handle_start_command(update, context)


async def handle_status_command(update, context):
    """Show current bot connection status."""
    from app.telegram.v3.context import get_active_context
    from app.telegram.v3.identity import get_display_name, resolve_user_identity
    from app.telegram.v3.screens.unlinked import show_unlinked_screen

    chat_id = update.effective_chat.id
    user, profile = resolve_user_identity(chat_id)
    if not user:
        await show_unlinked_screen(update)
        return

    name = get_display_name(user, profile)
    ctx = get_active_context(user, context.user_data)
    await update.message.reply_text(
        f"✅ <b>Telegram подключен</b>\n\n"
        f"👤 <b>Пользователь:</b> {name}\n"
        f"🎭 <b>Активная роль:</b> {ctx.upper()}\n"
        f"🆔 <b>Chat ID:</b> <code>{chat_id}</code>\n\n"
        "Для перехода в меню используйте /menu.",
        parse_mode="HTML",
    )


async def handle_miniapp_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    if not user or not update.effective_message:
        return
    from app.telegram.config import is_mini_app_permitted_for_chat_id, get_mini_app_url
    if not is_mini_app_permitted_for_chat_id(user.id):
        return

    from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
    app_url = get_mini_app_url()
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📱 Открыть Mini App (Pilot)", web_app=WebAppInfo(url=app_url))]
    ])
    await update.effective_message.reply_text(
        "👋 <b>BooStudy Mini App (Pilot)</b>\n\nНажми кнопку ниже для открытия мобильного кабинета:",
        reply_markup=keyboard,
        parse_mode="HTML"
    )


def _cleanup_db_session() -> None:
    """Release SQLAlchemy scoped session after a PTB handler completes outside Flask requests."""
    from app.models import db
    try:
        if not db.session.is_active:
            db.session.rollback()
    except Exception:
        pass
    try:
        db.session.remove()
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass


def _extract_callback_label(callback_query) -> str:
    data = getattr(callback_query, 'data', None) or ''
    msg = getattr(callback_query, 'message', None)
    markup = getattr(msg, 'reply_markup', None)
    keyboard = getattr(markup, 'inline_keyboard', None) or []
    for row in keyboard:
        for btn in row:
            if getattr(btn, 'callback_data', None) == data and getattr(btn, 'text', None):
                return str(btn.text).strip()[:80]
    return ''


def _emit_incoming_tg_event(update: Update, *, status: str = 'ok', error_summary: str = '') -> None:
    try:
        import re as _re
        from app.telemetry.product_events import emit_telegram_event
        from app.telegram.v3.identity import resolve_user_identity

        chat = getattr(update, 'effective_chat', None)
        tg_user = getattr(update, 'effective_user', None)
        chat_id = getattr(chat, 'id', None)
        if not chat_id:
            return
        try:
            tg_uname_sync = getattr(tg_user, 'username', None)
            if tg_uname_sync:
                from app.telegram.username_sync import sync_profile_tg_username_from_update
                sync_profile_tg_username_from_update(int(chat_id), str(tg_uname_sync))
        except Exception:
            pass
        user, _profile = resolve_user_identity(int(chat_id))
        if user:
            actor_id = int(user.id)
            actor_role = str(getattr(user, 'role', 'student') or 'student').lower()
            uname = getattr(user, 'username', None)
            actor_name = f"@{uname} (#{actor_id})" if uname else f"#{actor_id}"
        else:
            actor_id = None
            actor_role = 'guest'
            tg_uname = getattr(tg_user, 'username', None)
            actor_name = f"Гость Telegram (@{tg_uname}, chat #{chat_id})" if tg_uname else f"Гость Telegram (chat #{chat_id})"

        cq = getattr(update, 'callback_query', None)
        msg = getattr(update, 'message', None)
        action = 'Взаимодействие в боте'
        target = ''
        technical = {'chat_id': int(chat_id)}
        if cq is not None:
            cb_data = str(getattr(cq, 'data', '') or '')
            btn_label = _extract_callback_label(cq)
            action = f'Нажал(а) кнопку «{btn_label}»' if btn_label else 'Нажал(а) кнопку в боте'
            technical['callback_data'] = cb_data[:120]
        elif msg is not None and getattr(msg, 'text', None):
            raw = str(msg.text).strip()
            if raw.startswith('/'):
                cmd = raw.split()[0].split('@')[0].lower()
                _CMD_LABELS = {
                    '/start': 'Открыл(а) главное меню (/start)',
                    '/menu': 'Открыл(а) главное меню (/menu)',
                    '/help': 'Открыл(а) справку (/help)',
                    '/settings': 'Открыл(а) настройки (/settings)',
                    '/role': 'Открыл(а) смену роли (/role)',
                    '/status': 'Проверил(а) статус привязки (/status)',
                    '/qa': 'Открыл(а) QA-пульт (/qa)',
                    '/support': 'Открыл(а) поддержку (/support)',
                    '/unlink': 'Отвязал(а) Telegram (/unlink)',
                }
                action = _CMD_LABELS.get(cmd, f'Команда {cmd}')
                if cmd in ('/start', '/link') and len(raw.split()) > 1:
                    target = 'BS-***'
            elif _re.match(r'^(BS-[A-Z0-9]{4,12}|[A-Z0-9]{6,8})$', raw, flags=_re.IGNORECASE):
                action = 'Ввёл(а) код привязки (BS-***)'
                target = 'BS-***'
            else:
                safe = _re.sub(r'\bBS-[A-Z0-9]{4,12}\b', 'BS-***', raw, flags=_re.IGNORECASE)
                action = 'Отправил(а) сообщение в бот'
                target = safe[:120]
        emit_telegram_event(
            action=action,
            actor_role=actor_role,
            actor_id=actor_id,
            actor_name=actor_name,
            section='ТГ-бот · Меню',
            target=target,
            status=status,
            error_summary=error_summary[:300] if error_summary else '',
            technical=technical,
        )
    except Exception:
        pass


def _with_db_cleanup(handler):
    @functools.wraps(handler)
    async def _wrapped(update: Update, context: ContextTypes.DEFAULT_TYPE):
        err = ''
        st = 'ok'
        try:
            return await handler(update, context)
        except Exception as exc:
            st = 'error'
            err = f'{type(exc).__name__}: {exc}'
            raise
        finally:
            _emit_incoming_tg_event(update, status=st, error_summary=err)
            _cleanup_db_session()
    return _wrapped


def register_v3_handlers(application: Application) -> None:
    """Register all BooStudy Bot V3 commands, callbacks, and message dispatchers.

    Ensures single source of truth for Telegram handlers and avoids dual-handling conflicts.
    """
    logger.info("Registering BooStudy Bot V3 handlers")

    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled():
        from app.telegram.v3.screens.lesson_note import handle_callback
        application.add_handler(CallbackQueryHandler(_with_db_cleanup(handle_callback), pattern=r'^lesson_hw_note:\d+$'))
    else:
        from app.telegram.handlers import (
            LESSON_HW_NOTE_REMIND, LESSON_HW_NOTE_TEXT, lesson_hw_note_cancel,
            lesson_hw_note_receive_remind, lesson_hw_note_receive_text, lesson_hw_note_start,
        )
        application.add_handler(ConversationHandler(
            entry_points=[CallbackQueryHandler(_with_db_cleanup(lesson_hw_note_start), pattern=r'^lesson_hw_note:\d+$')],
            states={
                LESSON_HW_NOTE_TEXT: [MessageHandler(filters.TEXT & filters.ChatType.PRIVATE & ~filters.COMMAND,
                                                   _with_db_cleanup(lesson_hw_note_receive_text))],
                LESSON_HW_NOTE_REMIND: [MessageHandler(filters.TEXT & filters.ChatType.PRIVATE & ~filters.COMMAND,
                                                     _with_db_cleanup(lesson_hw_note_receive_remind))],
            },
            fallbacks=[CommandHandler('cancel', _with_db_cleanup(lesson_hw_note_cancel))],
            allow_reentry=True, conversation_timeout=900,
        ))

    # 1. Primary Commands
    from app.telegram.v3.screens.support import command as handle_support_command
    from app.telegram.v3.screens.release_updates import handle_updates_command
    from app.telegram.v3.screens.release_feedback import (
        handle_release_feedback_callback,
        handle_release_stats_callback,
        handle_release_stats_command,
    )
    for command, handler in (
        ("start", handle_start_command), ("menu", handle_menu_command),
        ("help", handle_help_command), ("settings", handle_settings_command),
        ("role", handle_role_command), ("unlink", handle_unlink_command),
        ("cancel", handle_cancel_command), ("link", handle_link_command_alias),
        ("status", handle_status_command), ("miniapp", handle_miniapp_command),
        ("pilot", handle_miniapp_command), ("support", handle_support_command),
        ("updates", handle_updates_command),
        ("release_stats", handle_release_stats_command),
    ):
        application.add_handler(CommandHandler(command, _with_db_cleanup(handler), filters=filters.ChatType.PRIVATE))

    from app.qa.bot_service import handle_qa_callback, handle_qa_command
    application.add_handler(CommandHandler("qa", _with_db_cleanup(handle_qa_command), filters=filters.ChatType.PRIVATE))
    application.add_handler(CallbackQueryHandler(_with_db_cleanup(handle_qa_callback), pattern=r"^qa:"))

    # 1b. Release feedback & statistics callbacks (work across any historical message)
    application.add_handler(CallbackQueryHandler(_with_db_cleanup(handle_release_feedback_callback), pattern=r"^relfb:"))
    application.add_handler(CallbackQueryHandler(_with_db_cleanup(handle_release_stats_callback), pattern=r"^relstats:"))

    # 2. V3 Callback Query Handler (handles all v3:* actions)
    application.add_handler(CallbackQueryHandler(_with_db_cleanup(handle_v3_callback), pattern=r"^v3:"))

    # 3. Private Text Message Handler (link codes, interactive responses, fallbacks)
    application.add_handler(
        MessageHandler(
            filters.TEXT & filters.ChatType.PRIVATE & ~filters.COMMAND,
            _with_db_cleanup(handle_text_message),
        )
    )

    logger.info("BooStudy Bot V3 handlers successfully registered")
