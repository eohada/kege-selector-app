"""Central request and callback router for BooStudy Bot V3.

Dispatches commands, text inputs (including link codes), and inline callback queries
to appropriate domain screens with strict server-side RBAC validation.
"""
from __future__ import annotations

import logging
from typing import Any, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from app.models import db, User
from app.telegram.config import APP_URL
from app.telegram.link_api import call_link_bot_api
from app.telegram.linking import (TelegramLinkConflict, TelegramLinkInvalid, link_telegram_identity,
                                  lock_link_profile)
from app.telegram.v3.constants import (
    CB_PREFIX,
    CMD_CANCEL,
    CMD_HELP,
    CMD_MENU,
    CMD_ROLE,
    CMD_SETTINGS,
    CMD_START,
    CMD_UNLINK,
    DOMAIN_ADMIN,
    DOMAIN_BROADCAST,
    DOMAIN_CONTEXT,
    DOMAIN_CREATOR,
    DOMAIN_NAV,
    DOMAIN_PARENT,
    DOMAIN_PREVIEW,
    DOMAIN_SETTINGS,
    DOMAIN_STUDENT,
    DOMAIN_TEACHER,
)
from app.telegram.v3.context import (
    available_contexts,
    get_active_context,
    switch_context,
    toggle_creator_mode,
)
from app.telegram.v3.identity import (
    get_display_name,
    record_start_lead,
    resolve_user_identity,
    touch_interaction,
)
from app.telegram.v3.screens.admin import (
    retry_admin_delivery,
    show_admin_failed_deliveries,
    show_admin_home,
    show_admin_metrics,
    show_admin_problems,
    show_admin_user_card,
    show_admin_users_list,
)
from app.telegram.v3.screens.admin_notifications import (
    show_admin_notifications_hub,
    show_admin_role_policy_detail,
    show_admin_roles_overview,
    show_admin_user_inspection_details,
    show_admin_user_inspection_list,
)
from app.telegram.v3.screens.broadcast import (
    clear_draft,
    execute_broadcast_send,
    handle_broadcast_text_input,
    prompt_broadcast_button_label,
    prompt_broadcast_custom_text,
    prompt_broadcast_custom_title,
    set_broadcast_audience,
    set_broadcast_category,
    set_broadcast_template,
    show_broadcast_campaign_details,
    show_broadcast_center_start,
    show_broadcast_history,
    show_broadcast_preview,
    show_broadcast_step_button,
    show_broadcast_step_text,
)
from app.telegram.v3.screens.creator import show_creator_home
from app.telegram.v3.screens.parent import (
    show_parent_child_digest,
    show_parent_child_hw_item,
    show_parent_child_hw_list,
    show_parent_child_schedule,
    show_parent_child_view,
    show_parent_home,
)
from app.telegram.v3.screens.preview import show_notification_preview
from app.telegram.v3.screens.settings import (
    execute_reset_preferences,
    execute_unlink,
    show_category_events_menu,
    show_event_detail_card,
    show_help_screen,
    show_notifications_role_selector,
    show_reset_preferences_dialog,
    show_role_categories_menu,
    show_role_switcher_menu,
    show_settings_home,
    show_unlink_confirmation,
    toggle_event_preference,
)
from app.telegram.v3.screens.teacher_student_notifications import (
    show_delivery_comparison_mode,
    show_student_notification_details,
    show_teacher_students_list as show_teacher_students_list_notif,
)
from app.telegram.v3.screens.student import (
    show_student_help,
    show_student_hw_item,
    show_student_hw_list,
    show_student_home,
    show_student_lesson_card,
    show_student_progress,
    show_student_schedule,
)
from app.telegram.v3.screens.teacher import (
    show_teacher_home,
    show_teacher_review_queue,
    show_teacher_schedule,
    show_teacher_student_card,
    show_teacher_student_hw_list,
    show_teacher_student_schedule,
    show_teacher_students_list,
    show_teacher_submission_item,
)
from app.telegram.v3.screens.unlinked import get_profile_connect_url, show_unlinked_screen
from app.telegram.v3.ui import card_header, escape, render_screen

logger = logging.getLogger(__name__)


def check_domain_access(user: User, domain: str) -> bool:
    """Validate server-side whether user has rights to access domain actions."""
    actual_roles = {str(r).lower() for r in (user.roles() if hasattr(user, "roles") else [user.role])}
    allowed = available_contexts(user)
    if domain == 'work':
        from app.telegram.sessions import ecosystem_enabled
        return ecosystem_enabled()

    if domain == DOMAIN_STUDENT:
        return "student" in allowed or "student" in actual_roles or "creator" in actual_roles
    if domain == DOMAIN_TEACHER:
        return "teacher" in allowed or "tutor" in allowed or bool(actual_roles & {"teacher", "tutor", "creator"})
    if domain == DOMAIN_PARENT:
        return "parent" in allowed or "parent" in actual_roles or "creator" in actual_roles
    if domain == DOMAIN_ADMIN:
        return "admin" in allowed or "chief_admin" in allowed or bool(actual_roles & {"admin", "chief_admin", "creator"})
    if domain == DOMAIN_CREATOR:
        return "creator" in actual_roles
    if domain == DOMAIN_PREVIEW:
        return True
    if domain == DOMAIN_BROADCAST:
        return bool(actual_roles & {"creator", "chief_admin", "admin", "teacher", "tutor"}) or bool(set(allowed) & {"teacher", "tutor", "admin", "chief_admin", "creator"})
    return domain in {DOMAIN_NAV, DOMAIN_CONTEXT, DOMAIN_SETTINGS}


async def dispatch_active_home(
    update: Update,
    user: User,
    active_context: str | None = None,
    user_data: dict | None = None,
) -> None:
    """Route user to the dashboard corresponding to their current active context."""
    if not active_context:
        active_context = get_active_context(user, user_data)

    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled():
        from app.telegram.v3.screens.workspace import show_home
        await show_home(update, user, active_context)
        return

    if active_context == "creator":
        await show_creator_home(update, user)
    elif active_context in ("teacher", "tutor"):
        await show_teacher_home(update, user)
    elif active_context == "student":
        await show_student_home(update, user)
    elif active_context == "parent":
        await show_parent_home(update, user)
    elif active_context in ("admin", "chief_admin"):
        await show_admin_home(update, user)
    else:
        role = str(getattr(user, "role", "student")).lower()
        if role == "creator":
            await show_creator_home(update, user)
        elif role in ("teacher", "tutor"):
            await show_teacher_home(update, user)
        elif role == "parent":
            await show_parent_home(update, user)
        elif role in ("admin", "chief_admin"):
            await show_admin_home(update, user)
        else:
            await show_student_home(update, user)


def attempt_link_by_code_or_token(
    chat_id: int,
    tg_user: Any,
    token_str: str,
) -> Tuple[bool, str, User | None]:
    """Attempt account linking using a short code or deep link token.

    Returns (success, message, linked_user).
    """
    token = (token_str or "").strip()
    if not token:
        return False, "Код не указан.", None
    if (type(chat_id) is not int or chat_id <= 0 or not tg_user
            or getattr(tg_user, 'id', None) != chat_id):
        return False, "Подключите Telegram в личном чате с ботом.", None
    from app.telegram.sessions import ecosystem_enabled, rate_allowed, SessionUnavailable
    if ecosystem_enabled():
        try:
            if not rate_allowed('link', str(chat_id), limit=5, seconds=60) or not rate_allowed('link_global', 'all', limit=300, seconds=60):
                return False, "Слишком много попыток. Попробуйте через минуту.", None
        except SessionUnavailable:
            return False, "Привязка временно недоступна.", None

    tg_username = getattr(tg_user, "username", None) if tg_user else None
    tg_user_id = getattr(tg_user, "id", None) if tg_user else chat_id

    # Check the one-time linking code (BS-XXXXXX).
    if token.upper().startswith("BS-") or (len(token) in (6, 8) and token.isalnum()):
        try:
            profile = lock_link_profile(db.session, code=token)
        except TelegramLinkInvalid as exc:
            db.session.rollback()
            if exc.reason == 'expired_code':
                return False, "Срок действия кода истек. Сгенерируйте новый код в профиле.", None
            return False, "Код привязки не найден или неверен. Сгенерируйте новый в карточке профиля на сайте.", None

        try:
            link_telegram_identity(
                db.session,
                user=profile.user,
                profile=profile,
                chat_id=chat_id,
                telegram_username=tg_username,
                telegram_user_id=tg_user_id,
            )
            db.session.commit()
            return True, "Аккаунт успешно привязан!", profile.user
        except TelegramLinkConflict:
            db.session.rollback()
            return False, "Этот Telegram уже привязан к другому активному аккаунту BooStudy.", None
        except Exception as e:
            db.session.rollback()
            logger.error("Error linking by code: %s", type(e).__name__)
            return False, "Не удалось выполнить привязку. Попробуйте позже.", None

    # 3. Check 16+ hex token from deep link
    if len(token) >= 16:
        try:
            profile = lock_link_profile(db.session, token=token)
        except TelegramLinkInvalid as exc:
            db.session.rollback()
            if exc.reason == 'expired_code':
                return False, "Срок действия ссылки истек. Откройте профиль и нажмите кнопку снова.", None
            profile = None
        if profile:
            try:
                link_telegram_identity(
                    db.session,
                    user=profile.user,
                    profile=profile,
                    chat_id=chat_id,
                    telegram_username=tg_username,
                    telegram_user_id=tg_user_id,
                )
                db.session.commit()
                return True, "Аккаунт успешно привязан!", profile.user
            except TelegramLinkConflict:
                db.session.rollback()
                return False, "Этот Telegram уже привязан к другому активному аккаунту BooStudy.", None
            except Exception as e:
                db.session.rollback()
                logger.error("Error linking by token: %s", type(e).__name__)
                return False, "Не удалось выполнить привязку. Попробуйте позже.", None

        # Fallback to call_link_bot_api if DB lookup yielded nothing
        if APP_URL:
            try:
                res = call_link_bot_api(
                    chat_id=chat_id,
                    telegram_id=f"@{tg_username}" if tg_username else None,
                    link_token=token,
                    app_url=APP_URL,
                )
                if res and res.get("status") == 200 and (res.get("data") or {}).get("success"):
                    u, _ = resolve_user_identity(chat_id)
                    return True, "Аккаунт успешно привязан!", u
            except Exception as e:
                logger.warning("call_link_bot_api fallback failed: %s", e)

        return False, "Ссылка привязки недействительна или устарела.", None

    return False, "Неизвестный формат кода привязки.", None


# ---------------------------------------------------------------------------
# Command Handlers
# ---------------------------------------------------------------------------

def clear_pending_answer(chat_id):
    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled():
        from app.telegram.v3.screens.work_answers import clear_input
        from app.telegram.v3.screens.lesson_note import clear_draft
        clear_input(chat_id)
        clear_draft(chat_id)


async def handle_start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start [token_or_code]."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    tg_user = update.effective_user

    touch_interaction(chat_id)
    record_start_lead(
        chat_id,
        username=getattr(tg_user, "username", None),
        first_name=getattr(tg_user, "first_name", None),
        last_name=getattr(tg_user, "last_name", None),
    )

    token = (context.args[0] if context.args else "").strip()
    if token:
        success, msg, linked_user = attempt_link_by_code_or_token(chat_id, tg_user, token)
        if success and linked_user:
            name = get_display_name(linked_user)
            welcome_text = (
                f"{card_header('🎉 BooStudy · Аккаунт привязан', 'Связь успешно установлена')}\n"
                f"Здравствуйте, <b>{escape(name)}</b>!\n"
                "Ваш Telegram-аккаунт успешно подключен к платформе BooStudy.\n\n"
                "Ниже открыта ваша главная страница."
            )
            await update.message.reply_text(welcome_text, parse_mode="HTML")
            await dispatch_active_home(update, linked_user, user_data=context.user_data)
            return
        else:
            err_text = (
                f"{card_header('⚠️ BooStudy · Ошибка привязки', 'Не удалось связать аккаунт')}\n"
                f"{escape(msg)}\n\n"
                "Откройте ваш профиль на сайте и попробуйте подключить Telegram снова."
            )
            keyboard = [[InlineKeyboardButton("🔗 Открыть профиль BooStudy", url=get_profile_connect_url())]]
            await update.message.reply_text(err_text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
            return

    # No token provided: check if already linked
    user, _ = resolve_user_identity(chat_id)
    if user:
        if update.message:
            try:
                from telegram import ReplyKeyboardRemove
                rm = await update.message.reply_text("Обновляю меню…", reply_markup=ReplyKeyboardRemove())
                try:
                    await rm.delete()
                except Exception:
                    pass
            except Exception:
                pass
        from app.telegram.sessions import ecosystem_enabled
        if ecosystem_enabled():
            from app.telegram.v3.screens.support import clear_input
            clear_input(user)
        await dispatch_active_home(update, user, user_data=context.user_data)
    else:
        await show_unlinked_screen(update)


async def handle_menu_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /menu."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    if user:
        from app.telegram.sessions import ecosystem_enabled
        if ecosystem_enabled():
            from app.telegram.v3.screens.support import clear_input
            clear_input(user)
        await dispatch_active_home(update, user, user_data=context.user_data)
    else:
        await show_unlinked_screen(update)


async def handle_help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /help."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)
    await show_help_screen(update, user)


async def handle_settings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /settings."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    if user:
        active_ctx = get_active_context(user, context.user_data)
        await show_settings_home(update, user, active_context=active_ctx)
    else:
        await show_unlinked_screen(update)


async def handle_role_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /role."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    if user:
        active_ctx = get_active_context(user, context.user_data)
        await show_role_switcher_menu(update, user, current_context=active_ctx)
    else:
        await show_unlinked_screen(update)


async def handle_unlink_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /unlink."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    if user:
        await show_unlink_confirmation(update, user)
    else:
        await show_unlinked_screen(update)


async def handle_cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /cancel."""
    chat_id = update.effective_chat.id
    clear_pending_answer(chat_id)
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    if user:
        from app.telegram.sessions import ecosystem_enabled
        if ecosystem_enabled():
            from app.telegram.v3.screens.support import clear_input
            clear_input(user)
            from app.telegram.sessions import _call, _client, _key
            _call(lambda: _client().delete(_key('search', str(chat_id))))
            from app.telegram.v3.screens.broadcast import clear_draft, save_persistent_draft
            clear_draft(user.id)
            save_persistent_draft(user.id)
        await dispatch_active_home(update, user, user_data=context.user_data)
    else:
        await show_unlinked_screen(update)


# ---------------------------------------------------------------------------
# Text Message Handler (Link codes and general messages)
# ---------------------------------------------------------------------------

async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    from app.telegram.sessions import ecosystem_enabled, SessionUnavailable
    if not ecosystem_enabled():
        await _handle_text_message(update, context)
        return
    from app.telegram.v3 import navigation as nav
    from app.telegram.v3.screens.broadcast import load_persistent_draft, save_persistent_draft
    chat = update.effective_chat
    if not chat or chat.type != 'private':
        return
    lock = intent = None
    user = None
    try:
        lock = nav.acquire(chat.id)
        if not lock:
            await update.effective_message.reply_text('Предыдущее действие ещё выполняется.')
            return
        state = nav.get_state(chat.id)
        intent = nav.set_intent(nav.Intent(chat.id, state.get('stack', [nav.HOME]) if state else [nav.HOME], state))
        user, _ = resolve_user_identity(chat.id)
        if user:
            from app.telegram.v3.screens.support import handle_input as handle_support
            if await handle_support(update, user):
                return
            from app.telegram.v3.screens.lesson_note import handle_input as handle_lesson_note
            if await handle_lesson_note(update, user):
                return
            from app.telegram.v3.screens.work_answers import handle_input
            if await handle_input(update, user):
                return
            from app.telegram.v3.screens.workspace import handle_search
            if await handle_search(update, user):
                return
            load_persistent_draft(user.id)
        await _handle_text_message(update, context)
        if user:
            save_persistent_draft(user.id)
    except SessionUnavailable:
        await update.effective_message.reply_text('Навигация временно недоступна. Попробуйте позже.')
    finally:
        if intent is not None:
            nav.reset_intent(intent)
        if lock:
            try:
                nav.release(chat.id, lock)
            except SessionUnavailable:
                pass


async def _handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle incoming plain text: check for link codes (BS-XXXXXX) or prompt."""
    if not update.message or not update.message.text:
        return

    text = update.message.text.strip()
    chat_id = update.effective_chat.id
    tg_user = update.effective_user

    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    # If code entered while unlinked or explicitly sending code
    is_code_like = text.upper().startswith("BS-") or (len(text) in (6, 8) and text.isalnum())
    if is_code_like and not user:
        success, msg, linked_user = attempt_link_by_code_or_token(chat_id, tg_user, text)
        if success and linked_user:
            name = get_display_name(linked_user)
            welcome_text = (
                f"{card_header('🎉 BooStudy · Аккаунт привязан', 'Связь успешно установлена')}\n"
                f"Здравствуйте, <b>{escape(name)}</b>!\n"
                "Ваш Telegram-аккаунт успешно подключен к платформе BooStudy.\n\n"
                "Ниже открыта ваша главная страница."
            )
            await update.message.reply_text(welcome_text, parse_mode="HTML")
            await dispatch_active_home(update, linked_user, user_data=context.user_data)
            return
        else:
            err_text = (
                f"{card_header('⚠️ BooStudy · Ошибка привязки', 'Код не подошел')}\n"
                f"{escape(msg)}"
            )
            keyboard = [[InlineKeyboardButton("🔗 Открыть профиль BooStudy", url=get_profile_connect_url())]]
            await update.message.reply_text(err_text, reply_markup=InlineKeyboardMarkup(keyboard), parse_mode="HTML")
            return

    # If user is not linked and sends general text
    if not user:
        await show_unlinked_screen(update)
        return

    # Check if user is actively entering text/title/URL in Broadcast Wizard
    handled_broadcast = await handle_broadcast_text_input(update, user, text)
    if handled_broadcast:
        return

    # User is linked and sent general text: offer quick jump to /menu
    prompt_text = (
        "💡 Используйте встроенные кнопки и меню для навигации по платформе."
    )
    keyboard = [
        [InlineKeyboardButton("🏠 Открыть главное меню", callback_data=f"{CB_PREFIX}:{DOMAIN_NAV}:home")],
        [InlineKeyboardButton("⚙️ Настройки", callback_data=f"{CB_PREFIX}:{DOMAIN_SETTINGS}:home")],
    ]
    await update.message.reply_text(
        prompt_text,
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


# ---------------------------------------------------------------------------
# Callback Query Dispatcher (v3:*)
# ---------------------------------------------------------------------------

async def handle_v3_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    import time as _time
    _started_at = _time.monotonic()
    from app.telegram.sessions import SessionUnavailable, ecosystem_enabled
    from app.telegram.workspace import WorkspaceError
    chat, sender, query = update.effective_chat, update.effective_user, update.callback_query
    if not query or not chat or chat.type != 'private' or not sender or chat.id != sender.id:
        if query:
            await query.answer('Откройте личный чат с ботом.', show_alert=True)
        return
    try:
        from app.telemetry.product_events import emit_telegram_event
        route_raw = str(query.data or '')
        route_parts = route_raw.split(':')
        short_action = ':'.join(route_parts[:3]) if len(route_parts) >= 3 else route_raw[:40]
        full_name = ' '.join(filter(None, (getattr(sender, 'first_name', None), getattr(sender, 'last_name', None))))
        uname = getattr(sender, 'username', None)
        actor_label = f'{full_name} (@{uname}, #{sender.id})'.strip() if uname else f'{full_name} (#{sender.id})'.strip()
        emit_telegram_event(
            action=f'Нажал кнопку: {short_action}',
            actor_role='guest',
            actor_id=sender.id,
            actor_name=actor_label,
            section='ТГ-бот / Навигация',
            target=short_action,
            status='ok',
            duration_ms=int((_time.monotonic() - _started_at) * 1000),
            technical={'route_prefix': short_action},
        )
    except Exception:
        pass
    if not ecosystem_enabled():
        await _dispatch_v3_callback(update, context)
        return

    from app.telegram.v3 import navigation as nav
    route = query.data or ''
    lock = None
    intent = None
    draft_user = None
    try:
        if route.startswith('v3:nav:hide:'):
            hidden = await nav.hide_temporary_card(update, route.split(':', 3)[3])
            await query.answer('Карточка скрыта.' if hidden else 'Карточка устарела.', show_alert=not hidden)
            return
        if not route.startswith('v3:work:find:'):
            from app.telegram.sessions import _call, _client, _key
            _call(lambda: _client().delete(_key('search', str(chat.id))))
        lock = nav.acquire(chat.id)
        if not lock:
            await query.answer('Предыдущее действие ещё выполняется.')
            return
        state = nav.get_state(chat.id)
        message_id = getattr(query.message, 'message_id', None)
        if (state and state.get('message_id') != message_id) or (not state and route != nav.HOME):
            await query.answer('Экран устарел. Откройте /menu.', show_alert=True)
            return
        from app.telegram.v3.screens.work_answers import clear_input
        from app.telegram.v3.screens.lesson_note import clear_draft
        clear_input(chat.id)
        clear_draft(chat.id)
        if route == 'v3:nav:guide':
            await nav.send_temporary_card(update,
                '<b>Навигация</b>\nИспользуйте кнопки для перехода между разделами. '
                '«Назад» возвращает к предыдущему экрану, «Скрыть» закрывает только эту карточку.')
            await query.answer()
            return
        stack = state.get('stack', [nav.HOME]) if state else [nav.HOME]
        if route == 'v3:nav:back':
            stack = stack[:-1] if len(stack) > 1 else [nav.HOME]
            route = stack[-1]
        elif route in {'v3:cre:toggle_mode'} or route.startswith('v3:ctx:set:'):
            stack = [nav.HOME]
        else:
            stack = nav.next_stack(stack, route)
        if route.startswith('v3:bc:'):
            from app.telegram.v3.screens.broadcast import load_persistent_draft
            draft_user, _ = resolve_user_identity(chat.id)
            if draft_user:
                load_persistent_draft(draft_user.id)
        intent = nav.set_intent(nav.Intent(chat.id, stack, state))
        await _dispatch_v3_callback(update, context, route)
        if draft_user:
            from app.telegram.v3.screens.broadcast import save_persistent_draft
            save_persistent_draft(draft_user.id)
    except SessionUnavailable:
        await query.answer('Навигация временно недоступна. Попробуйте позже.', show_alert=True)
    except WorkspaceError:
        await query.answer('Экран устарел или доступ изменился. Откройте /menu.', show_alert=True)
    except (ValueError, TypeError, IndexError):
        logger.warning('Invalid Telegram callback parameters')
        await query.answer('Кнопка устарела. Откройте /menu.', show_alert=True)
    finally:
        if intent is not None:
            nav.reset_intent(intent)
        if lock:
            try:
                nav.release(chat.id, lock)
            except SessionUnavailable:
                pass


async def _dispatch_v3_callback(update: Update, context: ContextTypes.DEFAULT_TYPE, route=None) -> None:
    """Parse and dispatch all inline button callbacks with prefix 'v3:'."""
    query = update.callback_query
    if not query or not query.data:
        return

    chat_id = update.effective_chat.id
    touch_interaction(chat_id)
    user, _ = resolve_user_identity(chat_id)

    raw_data = route or query.data
    parts = raw_data.split(":")
    if len(parts) < 3 or parts[0] != CB_PREFIX:
        logger.warning("Unrecognized callback format: %s", raw_data)
        await query.answer("Действие не распознано", show_alert=False)
        return

    domain = parts[1]
    action = parts[2]
    params = parts[3:]

    # Public/Unlinked actions that don't require an active linked account:
    if not user:
        if domain == DOMAIN_SETTINGS and action == "help":
            await show_help_screen(update, user=None)
            return
        # Any other action from an unlinked chat redirects to unlinked screen
        await query.answer("Сначала привяжите аккаунт", show_alert=True)
        await show_unlinked_screen(update)
        return

    from app.telegram.sessions import ecosystem_enabled
    if ecosystem_enabled() and domain not in {'work', DOMAIN_NAV, DOMAIN_CONTEXT, DOMAIN_SETTINGS}:
        await query.answer('Экран устарел. Откройте /menu.', show_alert=True)
        return

    # Server-side RBAC authorization check
    if not check_domain_access(user, domain):
        logger.warning(
            "User %s attempted unauthorized access to domain '%s' (action=%s)",
            user.id, domain, action,
        )
        await query.answer("⚠️ Недостаточно прав для этого раздела", show_alert=True)
        await dispatch_active_home(update, user, user_data=context.user_data)
        return

    if domain == 'work':
        from app.telegram.v3.screens.workspace import handle
        if action not in {'support', 'supwrite', 'supsend', 'supdetail', 'supstatus', 'supstatuspick'}:
            from app.telegram.v3.screens.support import clear_input
            clear_input(user)
        await handle(update, user, get_active_context(user, context.user_data), action, params)
        return

    # ------------------ DOMAIN: NAV ------------------
    if domain == DOMAIN_NAV:
        if action == "home":
            await dispatch_active_home(update, user, user_data=context.user_data)
            return

    # ------------------ DOMAIN: CONTEXT ------------------
    elif domain == DOMAIN_CONTEXT:
        if action == "menu":
            active_ctx = get_active_context(user, context.user_data)
            await show_role_switcher_menu(update, user, current_context=active_ctx)
            return
        elif action == "set" and params:
            target_role = params[0]
            new_ctx = switch_context(user, target_role, context.user_data)
            await dispatch_active_home(update, user, active_context=new_ctx, user_data=context.user_data)
            return

    # ------------------ DOMAIN: STUDENT ------------------
    elif domain == DOMAIN_STUDENT:
        if action == "home":
            await show_student_home(update, user)
            return
        elif action == "sch":
            await show_student_schedule(update, user)
            return
        elif action in ("les", "lesson") and params:
            lesson_id = int(params[0])
            await show_student_lesson_card(update, user, lesson_id=lesson_id)
            return
        elif action == "help":
            await show_student_help(update, user)
            return
        elif action == "hw":
            category = "all"
            page = 1
            if len(params) == 1:
                if params[0].isdigit():
                    page = int(params[0])
                else:
                    category = params[0]
            elif len(params) >= 2:
                category = params[0]
                page = int(params[1]) if params[1].isdigit() else 1
            await show_student_hw_list(update, user, category=category, page=page)
            return
        elif action in ("hw_item", "hw_view") and params:
            assignment_id = int(params[0])
            category = "all"
            page = 1
            if len(params) == 2:
                if params[1].isdigit():
                    page = int(params[1])
                else:
                    category = params[1]
            elif len(params) >= 3:
                category = params[1]
                page = int(params[2]) if params[2].isdigit() else 1
            await show_student_hw_item(update, user, assignment_id=assignment_id, return_category=category, return_page=page)
            return
        elif action == "prog":
            await show_student_progress(update, user)
            return

    # ------------------ DOMAIN: TEACHER ------------------
    elif domain == DOMAIN_TEACHER:
        if action == "home":
            await show_teacher_home(update, user)
            return
        elif action == "sch":
            await show_teacher_schedule(update, user)
            return
        elif action == "queue":
            page = int(params[0]) if params else 1
            await show_teacher_review_queue(update, user, page=page)
            return
        elif action in ("q_item", "q") and params:
            submission_id = int(params[0])
            page = int(params[1]) if len(params) > 1 else 1
            await show_teacher_submission_item(update, user, submission_id=submission_id, return_page=page)
            return
        elif action == "st":
            page = int(params[0]) if params else 1
            await show_teacher_students_list(update, user, page=page)
            return
        elif action == "st_item" and params:
            student_id = int(params[0])
            page = int(params[1]) if len(params) > 1 else 1
            await show_teacher_student_card(update, user, student_id=student_id, return_page=page)
            return
        elif action == "st_hw" and params:
            student_id = int(params[0])
            page = int(params[1]) if len(params) > 1 else 1
            await show_teacher_student_hw_list(update, user, student_id=student_id, page=page)
            return
        elif action == "st_sch" and params:
            student_id = int(params[0])
            await show_teacher_student_schedule(update, user, student_id=student_id)
            return


        elif action == "st_notif":
            sub = params[0] if params else "list"
            if sub == "list":
                page = int(params[1]) if len(params) > 1 and params[1].isdigit() else 1
                await show_teacher_students_list_notif(update, user, page=page)
                return
            elif sub == "view" and len(params) > 1:
                await show_student_notification_details(update, user, student_user_id=int(params[1]))
                return
            elif sub == "cmp" and len(params) > 1:
                event_kind = params[2] if len(params) > 2 else None
                await show_delivery_comparison_mode(update, user, student_user_id=int(params[1]), event_kind=event_kind)
                return
        elif action in ("call_link", "call") and params:
            lesson_id = int(params[0])
            await query.answer(f"Урок #{lesson_id}: ссылка на видеокомнату LiveKit", show_alert=False)
            return
        elif action == "hw_note" and params:
            lesson_id = int(params[0])
            await query.answer(f"Урок #{lesson_id}: отправьте текст ДЗ сообщением", show_alert=True)
            return

    # ------------------ DOMAIN: PARENT ------------------
    elif domain == DOMAIN_PARENT:
        if action == "home":
            await show_parent_home(update, user)
            return
        elif action == "ch" and params:
            student_id = int(params[0])
            await show_parent_child_view(update, user, student_id=student_id)
            return
        elif action == "sch" and params:
            student_id = int(params[0])
            await show_parent_child_schedule(update, user, student_id=student_id)
            return
        elif action == "dig" and params:
            student_id = int(params[0])
            await show_parent_child_digest(update, user, student_id=student_id)
            return
        elif action == "hw" and params:
            student_id = int(params[0])
            page = int(params[1]) if len(params) > 1 else 1
            await show_parent_child_hw_list(update, user, student_id=student_id, page=page)
            return
        elif action == "hw_item" and len(params) >= 2:
            student_id = int(params[0])
            assignment_id = int(params[1])
            return_page = int(params[2]) if len(params) > 2 else 1
            await show_parent_child_hw_item(update, user, student_id=student_id, assignment_id=assignment_id, return_page=return_page)
            return

    # ------------------ DOMAIN: ADMIN ------------------
    elif domain == DOMAIN_ADMIN:
        if action == "home":
            await show_admin_home(update, user)
            return
        elif action == "metrics":
            await show_admin_metrics(update, user)
            return
        elif action == "probs":
            await show_admin_problems(update, user)
            return
        elif action == "deliveries":
            page = int(params[0]) if params else 1
            await show_admin_failed_deliveries(update, user, page=page)
            return
        elif action == "retry_dl" and params:
            delivery_id = int(params[0])
            page = int(params[1]) if len(params) > 1 else 1
            await retry_admin_delivery(update, user, delivery_id=delivery_id, return_page=page)
            return
        elif action == "notif":
            sub = params[0] if params else "hub"
            if sub == "hub":
                await show_admin_notifications_hub(update, user)
                return
            elif sub == "roles":
                await show_admin_roles_overview(update, user)
                return
            elif sub == "role_view" and len(params) > 1:
                await show_admin_role_policy_detail(update, user, role=params[1])
                return
            elif sub == "users":
                await show_admin_user_inspection_list(update, user)
                return
            elif sub == "u_inspect" and len(params) > 1:
                await show_admin_user_inspection_details(update, user, target_user_id=int(params[1]))
                return
        elif action == "u":
            page = int(params[0]) if params else 1
            role_filter = params[1] if len(params) > 1 else "all"
            await show_admin_users_list(update, user, page=page, role_filter=role_filter)
            return
        elif action == "u_item" and params:
            user_id = int(params[0])
            page = int(params[1]) if len(params) > 1 else 1
            role_filter = params[2] if len(params) > 2 else "all"
            await show_admin_user_card(update, user, target_user_id=user_id, return_page=page, return_role=role_filter)
            return

    # ------------------ DOMAIN: CREATOR ------------------
    elif domain == DOMAIN_CREATOR:
        if action == "home":
            await show_creator_home(update, user)
            return
        elif action == "toggle_mode":
            new_ctx = toggle_creator_mode(user, context.user_data)
            await dispatch_active_home(update, user, active_context=new_ctx, user_data=context.user_data)
            return

    # ------------------ DOMAIN: SETTINGS ------------------
    elif domain == DOMAIN_SETTINGS:
        if action == "home":
            active_ctx = get_active_context(user, context.user_data)
            await show_settings_home(update, user, active_context=active_ctx)
            return
        elif action == "help":
            await show_help_screen(update, user)
            return
        elif action == "notif":
            sub = params[0] if params else "roles"
            active_ctx = get_active_context(user, context.user_data)
            if sub == "roles":
                await show_notifications_role_selector(update, user, active_context=active_ctx)
                return
            elif sub == "role" and len(params) > 1:
                await show_role_categories_menu(update, user, role=params[1])
                return
            elif sub == "cat" and len(params) > 2:
                await show_category_events_menu(update, user, role=params[1], category=params[2])
                return
            elif sub == "ev" and len(params) > 3:
                await show_event_detail_card(update, user, role=params[1], category=params[2], kind=params[3])
                return
            elif sub == "toggle" and len(params) > 3:
                await toggle_event_preference(update, user, role=params[1], category=params[2], kind=params[3])
                return
            elif sub == "reset_ask" and len(params) > 1:
                await show_reset_preferences_dialog(update, user, role=params[1])
                return
            elif sub == "reset_do" and len(params) > 1:
                await execute_reset_preferences(update, user, role=params[1])
                return
            elif sub == "locked":
                await query.answer("🔒 Обязательное системное оповещение (отключение недоступно)", show_alert=True)
                return
            else:
                await show_notifications_role_selector(update, user, active_context=active_ctx)
                return
        elif action == "unlink":
            if params and params[0] == "do":
                await execute_unlink(update, user)
                return
            else:
                await show_unlink_confirmation(update, user)
                return

    # ------------------ DOMAIN: PREVIEW ------------------
    elif domain == DOMAIN_PREVIEW:
        if action == "noop":
            await query.answer("ℹ️ Это пример кнопки в режиме предпросмотра. В реальном уведомлении она ведёт к материалам платформы.", show_alert=False)
            return
        role = action
        kind = params[0] if params else "generic"
        await show_notification_preview(update, role=role, kind=kind)
        return

    # ------------------ DOMAIN: BROADCAST ------------------
    elif domain == DOMAIN_BROADCAST:
        if action == "start":
            await show_broadcast_center_start(update, user)
            return
        elif action == "aud" and params:
            await set_broadcast_audience(update, user, audience=params[0])
            return
        elif action == "cat" and params:
            await set_broadcast_category(update, user, category=params[0])
            return
        elif action == "tpl" and params:
            await set_broadcast_template(update, user, tpl_id=params[0])
            return
        elif action == "prompt_title":
            await prompt_broadcast_custom_title(update, user)
            return
        elif action == "prompt_text":
            await prompt_broadcast_custom_text(update, user)
            return
        elif action == "text_step":
            await show_broadcast_step_text(update, user)
            return
        elif action == "btn_step":
            await show_broadcast_step_button(update, user)
            return
        elif action == "prompt_btn_lbl":
            await prompt_broadcast_button_label(update, user)
            return
        elif action == "preview":
            await show_broadcast_preview(update, user)
            return
        elif action == "send":
            await execute_broadcast_send(update, user)
            return
        elif action == "hist":
            await show_broadcast_history(update, user)
            return
        elif action == "detail" and params:
            await show_broadcast_campaign_details(update, user, broadcast_id=int(params[0]))
            return
        elif action == "cancel":
            clear_draft(user.id)
            await show_broadcast_center_start(update, user)
            return

    # Fallback for unhandled action
    logger.warning("Unhandled V3 callback action: domain=%s, action=%s, params=%s", domain, action, params)
    await query.answer("Кнопка устарела. Откройте /menu.", show_alert=True)
