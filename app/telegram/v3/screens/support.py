"""Telegram support flow using the platform's scoped support commands."""
from __future__ import annotations

import secrets

from telegram import InlineKeyboardMarkup
from telegram.error import TelegramError

from app.telegram import support
from app.telegram.sessions import _call, _client, _key
from app.telegram.v3.screens.workspace import _app_button, _button, _get, _put
from app.telegram.v3.ui import escape, render_screen
from app.telegram.workspace import WorkspaceError, workspace_command, workspace_read
from app.utils.support_core import normalize_support_reason

STATUS = {'new': 'Новое', 'in_progress': 'В работе', 'resolved': 'Решено'}


def clear_input(user):
    _call(lambda: _client().delete(_key('support_input', str(user.id))))


def _set_input(user, role, data):
    import json
    _call(lambda: _client().setex(_key('support_input', str(user.id)), 900,
                                  json.dumps({'role': role, **data})))


def _footer(rows):
    rows.append([_button('Главное меню', 'v3:nav:home')])
    return InlineKeyboardMarkup(rows)


def _excerpt(value, limit):
    value = str(value or '')
    return escape(value[:limit]) + ('…' if len(value) > limit else '')


async def show(update, user, role, page=1):
    clear_input(user)
    data = support.own_list(user, {'page': page, 'page_size': 6})
    lines = ['🎧 <b>Поддержка BooStudy</b>', '', 'Создайте обращение или посмотрите ответы на предыдущие.']
    rows = [[_button('Новое обращение', 'v3:work:support:0')]]
    for item in data['items']:
        lines.extend(['', f'<b>№{item["id"]} · {escape(item["subtitle"])}</b>',
                      escape(STATUS.get(item['badge'], 'Статус обновлён'))])
        rows.append([_button(f'Открыть №{item["id"]}', f'v3:work:supdetail:{item["id"]}')])
    if not data['items']:
        lines.extend(['', 'У вас пока нет обращений.'])
    if page > 1 or data.get('has_more'):
        pages = []
        if page > 1:
            pages.append(_button('‹ Назад', f'v3:work:support:{page-1}'))
        if data.get('has_more'):
            pages.append(_button('Далее ›', f'v3:work:support:{page+1}'))
        rows.append(pages)
    app = _app_button(role, 'support')
    if app:
        rows.append([app])
    await render_screen(update, '\n'.join(lines), _footer(rows))


async def categories(update):
    rows = [[_button(label, 'v3:work:supwrite:' + category)] for category, label in support.CATEGORIES.items()]
    await render_screen(update, '<b>Новое обращение</b>\n\nВыберите тему вопроса.', _footer(rows))


async def prompt(update, user, role, args):
    if len(args) == 1 and args[0] in support.CATEGORIES:
        data = {'action': 'support.create', 'category': args[0]}
        title = support.CATEGORIES[args[0]]
    elif len(args) == 2 and args[0] in {'follow', 'reply'}:
        rid = int(args[1])
        if args[0] == 'reply':
            detail = workspace_read(user, role, 'operation_detail', {'kind': 'problems', 'id': rid})
            if not detail.get('can_manage'):
                raise WorkspaceError('operation_forbidden')
        else:
            support.own_detail(user, rid)
        data = {'action': 'support.reply' if args[0] == 'reply' else 'support.followup', 'id': rid}
        title = f'Обращение №{rid}'
    else:
        raise WorkspaceError('invalid_support_category', 400)
    _set_input(user, role, data)
    await render_screen(update, f'<b>{escape(title)}</b>\n\nНапишите одним сообщением, что хотите сообщить. '
                        'Не указывайте пароли и токены.', _footer([]))


async def handle_input(update, user):
    import json
    raw = _call(lambda: _client().get(_key('support_input', str(user.id))))
    if not raw or not update.effective_message or not update.effective_message.text:
        return False
    data = json.loads(raw)
    text = update.effective_message.text.strip()
    role = data.pop('role')
    action = data.pop('action')
    if action == 'support.status':
        if not normalize_support_reason(text):
            await update.effective_message.reply_text('Укажите причину до 300 символов без секретов.')
            return True
        data['reason'] = text
    elif not 10 <= len(text) <= 5000:
        await update.effective_message.reply_text('Напишите от 10 до 5000 символов.')
        return True
    else:
        data['text'] = text
    token = _put(user, role, {'support_action': action, 'data': {**data,
                 'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)}}, ttl=900)
    clear_input(user)
    try:
        await update.get_bot().delete_message(update.effective_chat.id, update.effective_message.message_id)
    except TelegramError:
        pass
    cancel = 'v3:work:list:problems:1' if action == 'support.status' else 'v3:work:support:1'
    rows = [[_button('Подтвердить' if action == 'support.status' else 'Отправить', 'v3:work:supsend:' + token)],
            [_button('Отменить', cancel)]]
    title = 'Изменить статус на «' + STATUS[data['status']] + '»' if action == 'support.status' else 'Проверьте сообщение'
    await render_screen(update, '<b>' + escape(title) + '</b>\n\n' + escape(text[:3500]), _footer(rows))
    return True


async def handle(update, user, role, action, args):
    if action == 'support':
        if args and args[0] == '0':
            clear_input(user)
            return await categories(update)
        return await show(update, user, role, max(1, min(int(args[0]) if args else 1, 200)))
    if action == 'supwrite':
        return await prompt(update, user, role, args)
    if action in {'supstatus', 'supstatuspick'} and args:
        rid = int(args[0])
        detail = workspace_read(user, role, 'operation_detail', {'kind': 'problems', 'id': rid})
        if not detail.get('can_manage'):
            raise WorkspaceError('operation_forbidden')
        if action == 'supstatus':
            rows = [[_button(STATUS[s], f'v3:work:supstatuspick:{rid}:{s}')] for s in detail['transitions']]
            return await render_screen(update, f'<b>Статус обращения №{rid}</b>', _footer(rows))
        if len(args) != 2 or args[1] not in detail['transitions']:
            raise WorkspaceError('invalid_operation', 400)
        _set_input(user, role, {'action': 'support.status', 'id': rid, 'status': args[1],
                                'expected_status': detail['status']})
        return await render_screen(update, '<b>Причина изменения</b>\n\nНапишите причину одним сообщением.', _footer([]))
    if action == 'supsend' and args:
        saved = _get(user, role, args[0])
        result = workspace_command(user, role, saved['support_action'], saved['data'])
        if saved['support_action'] == 'support.create':
            text = f'✅ <b>Обращение №{result["id"]} отправлено</b>\n\nСтатус и ответы доступны в разделе поддержки.'
        elif saved['support_action'] in {'support.reply', 'support.status'}:
            message = 'Ответ пользователю отправлен' if saved['support_action'] == 'support.reply' else 'Статус сохранён'
            return await render_screen(update, '<b>' + message + '</b>',
                                       _footer([[_button('Все обращения', 'v3:work:list:problems:1')]]))
        else:
            text = '<b>Сообщение отправлено</b>'
        rows = [[_button('Открыть обращение', f'v3:work:supdetail:{result["id"]}')]]
        return await render_screen(update, text, _footer(rows))
    if action == 'supdetail' and args:
        clear_input(user)
        detail = support.own_detail(user, int(args[0]))
        lines = [f'<b>Обращение №{detail["id"]}</b>', '', escape(detail['category']),
                 escape(STATUS.get(detail['status'], 'Статус обновлён')), '', _excerpt(detail['description'], 650)]
        for reply in detail['replies'][-2:]:
            lines.extend(['', '<b>Поддержка</b>' if reply['from_support'] else '<b>Вы</b>', _excerpt(reply['body'], 250)])
        rows = [[_button('Продолжить обсуждение', f'v3:work:supwrite:follow:{detail["id"]}')],
                [_button('Все обращения', 'v3:work:support:1')]]
        app = _app_button(role, 'support', {'id': detail['id']})
        if app:
            rows.append([app])
        return await render_screen(update, '\n'.join(lines), _footer(rows))
    raise WorkspaceError('screen_expired', 404)


async def command(update, context):
    from app.telegram.v3.context import get_active_context
    from app.telegram.v3.identity import resolve_user_identity
    from app.telegram.v3.screens.unlinked import show_unlinked_screen
    user, _ = resolve_user_identity(update.effective_chat.id)
    if not user:
        return await show_unlinked_screen(update)
    return await show(update, user, get_active_context(user, context.user_data))
