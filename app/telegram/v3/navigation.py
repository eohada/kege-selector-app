"""Durable navigation for bot screens. Only read routes may be replayed by Back."""
from __future__ import annotations

import json
import secrets
from contextvars import ContextVar
from dataclasses import dataclass

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, TelegramError

from app.telegram.sessions import SessionUnavailable, _call, _client, _key

HOME = 'v3:nav:home'
_READ_ACTIONS = {
    'nav': {'home'},
    'ctx': {'menu'},
    'stu': {'home', 'sch', 'les', 'lesson', 'hw', 'hw_item', 'hw_view', 'prog', 'help'},
    'tch': {'home', 'sch', 'queue', 'q_item', 'q', 'st', 'st_item', 'st_hw', 'st_sch', 'st_notif'},
    'par': {'home', 'ch', 'sch', 'dig', 'hw', 'hw_item'},
    'adm': {'home', 'metrics', 'probs', 'deliveries', 'u', 'u_item'},
    'cre': {'home'},
    'set': {'home', 'help'},
    'work': {'home', 'more', 'filters', 'list', 'result', 'item', 'answers', 'choices', 'digests', 'priorities', 'categories', 'category', 'support', 'supdetail', 'supstatus'},
}
_LOCK_RELEASE = "if redis.call('GET',KEYS[1])==ARGV[1] then return redis.call('DEL',KEYS[1]) end return 0"
_intent = ContextVar('telegram_navigation_intent', default=None)


def read_route(route: str) -> bool:
    if not isinstance(route, str) or len(route) > 64:
        return False
    parts = route.split(':')
    return len(parts) >= 3 and parts[0] == 'v3' and parts[2] in _READ_ACTIONS.get(parts[1], ())


def next_stack(stack: list[str], route: str) -> list[str]:
    stack = [item for item in stack if read_route(item)][-24:] or [HOME]
    if route == HOME:
        return [HOME]
    if not read_route(route):
        return stack
    if route in stack:
        return stack[:stack.index(route) + 1]
    return (stack + [route])[-24:]


def preferred_role(user_id: int) -> str | None:
    from app.telegram.role_preferences import preferred_role as read_role
    return read_role(user_id)


def remember_role(user_id: int, role: str) -> None:
    from app.telegram.role_preferences import remember_role as save_role
    save_role(user_id, role)


def get_state(chat_id: int) -> dict | None:
    def read():
        raw = _client().get(_key('navigation', str(chat_id)))
        return json.loads(raw) if raw else None
    return _call(read)


def save_state(chat_id: int, message_id: int, stack: list[str]) -> None:
    data = json.dumps({'message_id': message_id, 'stack': stack}, separators=(',', ':'))
    _call(lambda: _client().setex(_key('navigation', str(chat_id)), 86400, data))


def acquire(chat_id: int) -> str | None:
    token = secrets.token_hex(16)
    return token if _call(lambda: _client().set(_key('navlock', str(chat_id)), token, nx=True, ex=60)) else None


def release(chat_id: int, token: str) -> None:
    _call(lambda: _client().eval(_LOCK_RELEASE, 1, _key('navlock', str(chat_id)), token))


@dataclass(frozen=True)
class Intent:
    chat_id: int
    stack: list[str]
    previous: dict | None


def set_intent(intent: Intent):
    return _intent.set(intent)


def reset_intent(token):
    _intent.reset(token)


def _toolbar(markup, stack):
    rows = [list(row) for row in (markup.inline_keyboard if markup else [])]
    if len(stack) > 1:
        cancel = next((button.callback_data for row in rows for button in row
                       if (getattr(button, 'callback_data', None) or '').split(':')[:3]
                       == ['v3', 'work', 'familycancel']), None)
        route = cancel or 'v3:nav:back'
        back = InlineKeyboardButton('Назад', callback_data=route)
        for i, row in enumerate(rows):
            if any(getattr(button, 'callback_data', None) == HOME for button in row):
                rows[i] = [back if 'назад' in button.text.lower() else button for button in row]
                if not any(getattr(button, 'callback_data', None) == route and 'назад' in button.text.lower()
                           for button in rows[i]):
                    rows[i].insert(0, back)
                break
        else:
            rows.append([back])
    return InlineKeyboardMarkup(rows)


async def render_navigation(update, text, markup) -> None:
    intent = _intent.get()
    chat_id = update.effective_chat.id
    lock = None if intent else acquire(chat_id)
    if not intent and not lock:
        return
    try:
        await _render_navigation(update, text, markup)
    finally:
        if lock:
            release(chat_id, lock)


async def _render_navigation(update, text, markup) -> None:
    """Edit callback screens, but answer commands with a new message."""
    chat_id = update.effective_chat.id
    intent = _intent.get()
    previous = intent.previous if intent else get_state(chat_id)
    if intent:
        stack = intent.stack
    else:
        command = (getattr(update.effective_message, 'text', '') or '').split(' ', 1)[0].split('@', 1)[0]
        route = {'/settings': 'v3:set:home', '/help': 'v3:set:help', '/role': 'v3:ctx:menu',
                 '/support': 'v3:work:support:1'}.get(command, HOME)
        stack = next_stack([], route)
    markup = _toolbar(markup, stack)
    bot = update.get_bot()
    old_id = previous.get('message_id') if previous else None
    message_id = None
    fresh_command = not intent and not getattr(update, 'callback_query', None) and command.startswith('/')
    if old_id and not fresh_command:
        try:
            await bot.edit_message_text(chat_id=chat_id, message_id=old_id, text=text,
                                        reply_markup=markup, parse_mode='HTML', disable_web_page_preview=True)
            message_id = old_id
        except BadRequest as exc:
            if 'message is not modified' in str(exc).lower():
                message_id = old_id
        except TelegramError:
            pass
    if message_id is None:
        message = await bot.send_message(chat_id=chat_id, text=text, reply_markup=markup,
                                         parse_mode='HTML', disable_web_page_preview=True)
        message_id = message.message_id
    save_state(chat_id, message_id, stack)
    if old_id and old_id != message_id:
        try:
            await bot.delete_message(chat_id=chat_id, message_id=old_id)
        except TelegramError:
            pass


async def send_temporary_card(update, text: str, markup=None) -> None:
    """Create an independently dismissible card without touching the active screen."""
    rows = [list(row) for row in (markup.inline_keyboard if markup else [])]
    nonce = secrets.token_urlsafe(16)
    rows.append([InlineKeyboardButton('Скрыть', callback_data=f'v3:nav:hide:{nonce}')])
    chat_id = update.effective_chat.id
    message = await update.get_bot().send_message(chat_id=chat_id, text=text,
        reply_markup=InlineKeyboardMarkup(rows), parse_mode='HTML', disable_web_page_preview=True)
    try:
        _call(lambda: _client().setex(_key('card', nonce), 86400, f'{chat_id}:{message.message_id}'))
    except SessionUnavailable:
        try:
            await update.get_bot().delete_message(chat_id=chat_id, message_id=message.message_id)
        except TelegramError:
            pass
        raise


async def hide_temporary_card(update, nonce: str) -> bool:
    query = update.callback_query
    if not query or not query.message or len(nonce) != 22 or not all(c.isalnum() or c in '-_' for c in nonce):
        return False
    chat_id, message_id = update.effective_chat.id, query.message.message_id
    key = _key('card', nonce)
    if _call(lambda: _client().get(key)) != f'{chat_id}:{message_id}':
        return False
    try:
        await update.get_bot().delete_message(chat_id=chat_id, message_id=message_id)
    except TelegramError:
        try:
            await update.get_bot().edit_message_text(chat_id=chat_id, message_id=message_id, text='Карточка скрыта.')
        except TelegramError:
            return False
    _call(lambda: _client().delete(key))
    return True
