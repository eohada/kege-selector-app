"""Student text answers in the bot, saved through the platform workflow."""
import json

from telegram import InlineKeyboardMarkup

from app.models import db
from app.telegram.sessions import _call, _client, _key
from app.telegram.v3.context import get_active_context
from app.telegram.v3.navigation import HOME
from app.telegram.v3.ui import escape, render_screen
from app.telegram.workspace import WorkspaceError, workspace_command, workspace_read

TEXT_TYPES = {'short_answer', 'long_answer'}
CHOICE_TYPES = {'single_choice', 'multiple_choice'}
PAGE_SIZE = 6


def clear_input(chat_id):
    _call(lambda: _client().delete(_key('answer', str(chat_id))))


def _detail(user, role, work):
    if role != 'student':
        raise WorkspaceError('work_forbidden')
    return workspace_read(user, role, 'work_detail', work)


async def show_answers(update, user, role, work, page=1):
    from app.telegram.v3.screens.workspace import _button, _footer, _put
    detail = _detail(user, role, work)
    tasks = [(index, task) for index, task in enumerate(detail['tasks'], 1)
             if task['editable'] and task['type'] in TEXT_TYPES | CHOICE_TYPES]
    pages = max(1, (len(tasks) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(int(page), pages))
    lines = ['<b>Ответы · ' + escape((detail['title'] or 'Работа')[:100]) + '</b>']
    rows = []
    for index, task in tasks[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
        lines.append(f'{index}. ' + escape(task['text'][:140] or 'Задание') +
                     (' · ответ сохранён' if task['value'] else ''))
        token = _put(user, role, {'work': work, 'task_id': task['id'], 'version': detail['version'], 'page': page})
        action = 'answer' if task['type'] in TEXT_TYPES else 'choices'
        rows.append([_button(f'Ответить · {index}', 'v3:work:' + action + ':' + token)])
    if not tasks:
        lines.append('Заданий для редактирования в боте нет. Остальные доступны в кабинете.')
    if pages > 1:
        links = []
        for label, number in [('‹', page - 1), ('›', page + 1)]:
            if 1 <= number <= pages:
                token = _put(user, role, {'work': work, 'page': number})
                links.append(_button(label, 'v3:work:answers:' + token))
        rows.append(links)
    if detail['can_submit']:
        token = _put(user, role, {'action': 'work.submit', 'data': {'id': detail['id'],
                     'version': detail['version'], 'confirmed': True}, 'prompt': 'Сдать работу?'})
        rows.append([_button('Сдать работу', 'v3:work:confirm:' + token)])
    item = {'id': work['assignment_id'], 'assignment_id': work['assignment_id'],
            'submission_id': detail['id'], 'student_id': work.get('student_id')}
    await render_screen(update, '\n'.join(lines)[:3800], _footer(rows, role, 'homework', item))


async def request_input(update, user, role, saved):
    from app.telegram.v3.screens.workspace import _button, _put
    detail = _detail(user, role, saved['work'])
    task = next((t for t in detail['tasks'] if t['id'] == saved['task_id']), None)
    if (detail['version'] != saved['version'] or not task or not task['editable']
            or task['type'] not in TEXT_TYPES):
        raise WorkspaceError('conflict', 409)
    chat_id = update.effective_chat.id
    state = {**saved, 'user_id': user.id, 'role': role}
    _call(lambda: _client().setex(_key('answer', str(chat_id)), 600, json.dumps(state)))
    resume = _put(user, role, {'work': saved['work'], 'page': saved.get('page', 1)})
    markup = InlineKeyboardMarkup([[_button('Отмена', 'v3:work:resume:' + resume)]])
    await render_screen(update, '<b>Введите ответ одним сообщением</b>\n' +
                        escape(task['text'][:1000]) + '\nДля отмены используйте /cancel.', markup)


def _choice(user, role, saved):
    detail = _detail(user, role, saved['work'])
    task = next((t for t in detail['tasks'] if t['id'] == saved['task_id']), None)
    if (detail['version'] != saved['version'] or not task or not task['editable']
            or task['type'] not in CHOICE_TYPES):
        raise WorkspaceError('conflict', 409)
    return detail, task


async def show_choices(update, user, role, saved):
    from app.telegram.v3.screens.workspace import _button, _put
    _, task = _choice(user, role, saved)
    try:
        selected = json.loads(task['value'] or '[]') if task['type'] == 'multiple_choice' else [task['value']]
    except (ValueError, TypeError):
        selected = []
    if not isinstance(selected, list):
        selected = []
    options = task['options']
    pages = max(1, (len(options) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(int(saved.get('option_page', 1)), pages))
    lines, rows = ['<b>Выберите ответ</b>', escape(task['text'][:700])], []
    for index, option in enumerate(options[(page - 1) * PAGE_SIZE:page * PAGE_SIZE], (page - 1) * PAGE_SIZE + 1):
        mark = ' ✓' if option['value'] in selected else ''
        lines.append(f'{index}. ' + escape(option['label'][:350]) + mark)
        token = _put(user, role, {**saved, 'value': option['value']})
        rows.append([_button(f'Выбрать · {index}' + mark, 'v3:work:select:' + token)])
    if pages > 1:
        links = []
        for label, number in [('‹', page - 1), ('›', page + 1)]:
            if 1 <= number <= pages:
                token = _put(user, role, {**saved, 'option_page': number})
                links.append(_button(label, 'v3:work:choices:' + token))
        rows.append(links)
    resume = _put(user, role, {'work': saved['work'], 'page': saved.get('page', 1)})
    rows.append([_button('К ответам', 'v3:work:resume:' + resume)])
    await render_screen(update, '\n'.join(lines)[:3800], InlineKeyboardMarkup(rows))


async def select_choice(update, user, role, saved):
    detail, task = _choice(user, role, saved)
    value = saved.get('value')
    options = [option['value'] for option in task['options']]
    if value not in options:
        raise WorkspaceError('invalid_answers', 400)
    if task['type'] == 'multiple_choice':
        try:
            selected = json.loads(task['value'] or '[]')
        except (ValueError, TypeError):
            raise WorkspaceError('conflict', 409) from None
        if not isinstance(selected, list):
            raise WorkspaceError('conflict', 409)
        selected = [item for item in selected if item != value] if value in selected else selected + [value]
        value = json.dumps([option for option in options if option in selected], ensure_ascii=False)
    workspace_command(user, role, 'work.save', {'id': detail['id'], 'version': detail['version'],
                      'answers': {str(task['id']): value}})
    await return_to_answers(update, user, role, saved)


async def return_to_answers(update, user, role, saved):
    from app.telegram.v3 import navigation as nav
    chat_id = update.effective_chat.id
    state = nav.get_state(chat_id)
    stack = (state or {}).get('stack', [nav.HOME])
    while len(stack) > 1 and stack[-1].startswith('v3:work:choices:'):
        stack = stack[:-1]
    intent = nav.set_intent(nav.Intent(chat_id, stack, state))
    try:
        await show_answers(update, user, role, saved['work'], saved.get('page', 1))
    finally:
        nav.reset_intent(intent)


async def handle_input(update, user):
    chat_id = update.effective_chat.id
    raw = _call(lambda: _client().get(_key('answer', str(chat_id))))
    if not raw:
        return False
    saved = json.loads(raw)
    role = get_active_context(user)
    try:
        if saved.get('user_id') != user.id or saved.get('role') != role or role != 'student':
            raise WorkspaceError('work_forbidden')
        text = (getattr(update.effective_message, 'text', '') or '').strip()
        if not text or len(text) > 4096:
            raise WorkspaceError('invalid_answers', 400)
        detail = _detail(user, role, saved['work'])
        task = next((t for t in detail['tasks'] if t['id'] == saved['task_id']), None)
        if (detail['version'] != saved['version'] or not task or not task['editable']
                or task['type'] not in TEXT_TYPES):
            raise WorkspaceError('conflict', 409)
        workspace_command(user, role, 'work.save', {'id': detail['id'], 'version': saved['version'],
                          'answers': {str(task['id']): text}})
    except WorkspaceError:
        db.session.rollback()
        clear_input(chat_id)
        await render_screen(update, 'Ответ не сохранён. Откройте работу заново и проверьте её состояние.',
                            InlineKeyboardMarkup([[_home_button(HOME)]]))
        return True
    clear_input(chat_id)
    await show_answers(update, user, role, saved['work'], saved.get('page', 1))
    return True


def _home_button(route):
    from app.telegram.v3.screens.workspace import _button
    return _button('Главное меню', route)
