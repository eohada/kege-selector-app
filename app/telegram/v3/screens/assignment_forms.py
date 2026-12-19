"""Teacher assignment selection and confirmation in the bot."""
from datetime import datetime
import json
import secrets

from telegram import InlineKeyboardMarkup

from app.assignments.telegram_builder import _guard
from app.telegram.sessions import _call, _client, _key
from app.telegram.v3.ui import escape, render_screen
from app.telegram.workspace import WorkspaceError, workspace_read
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import parse_local_to_utc, utc_now


def _check(user, role):
    from app.telegram.workspace import sections_for

    _guard(user, role)
    if not {'homework', 'students'} <= set(sections_for(user, role)):
        raise WorkspaceError('work_forbidden')


async def show(update, user, role, form=None, *, notice=None):
    from app.telegram.v3.screens.workspace import _button, _put

    _check(user, role)
    form = form or {'stage': 'students', 'students': [], 'tasks': [], 'page': 1, 'search': '', 'hard': False}
    stage = form['stage']

    def button(label, op, value=None, next_form=None):
        token = _put(user, role, {'assignment_form': next_form or form, 'assignment_op': op,
                                  'value': value}, ttl=600)
        return _button(label, 'v3:work:assign:' + token)

    rows = []
    if stage in {'students', 'bank', 'templates'}:
        page = form['page']
        source_page = (page - 1) // 3 + 1
        offset = ((page - 1) % 3) * 8
        section = 'students' if stage == 'students' else 'homework'
        data = workspace_read(user, role, section, {'mode': None if stage == 'students' else stage,
                                                    'page': source_page, 'search': form['search']})
        end = offset + (9 if (page - 1) % 3 == 2 else 8)
        items = data['items'][offset:end]
        selected = {v['id'] for v in form['students' if stage == 'students' else 'tasks']}
        for item in items:
            prefix = '✓ ' if stage != 'templates' and item['id'] in selected else ''
            row = [button(prefix + item['title'], 'pick', {'id': item['id'], 'title': item['title']})]
            if stage == 'bank':
                row.append(button('Текст', 'preview', item['id']))
            rows.append(row)
        nav = []
        if page > 1:
            nav.append(button('‹', 'page', page - 1))
        if end < len(data['items']) or (data.get('has_more') and source_page < 200):
            nav.append(button('›', 'page', page + 1))
        if nav:
            rows.append(nav)
        rows.append([button('Найти', 'search'), button('Очистить поиск', 'clear')] if form['search']
                    else [button('Найти', 'search')])
        if stage == 'students':
            if form['students']:
                rows.append([button('Выбранные ученики', 'stage', 'chosen_students')])
                rows.append([button('К заданиям', 'stage', 'bank')])
        else:
            rows.append([button('Из банка', 'stage', 'bank'), button('Из шаблона', 'stage', 'templates')])
            rows.append([button('К ученикам', 'stage', 'students')])
            if form['tasks']:
                rows.append([button('Выбранные задания', 'stage', 'chosen_tasks')])
                rows.append([button('Баллы', 'scores'), button('Данные работы', 'stage', 'details')])
        title = {'students': 'Выберите учеников', 'bank': 'Выберите задания', 'templates': 'Выберите шаблон'}[stage]
    elif stage in {'chosen_students', 'chosen_tasks'}:
        field = 'students' if stage == 'chosen_students' else 'tasks'
        title = 'Выбранные ученики' if field == 'students' else 'Выбранные задания'
        page = form['page']
        for item in form[field][(page - 1) * 8:page * 8]:
            label = item['title'] + (f' · {item["score"]} б.' if field == 'tasks' else '')
            rows.append([button(label + ' ×', 'remove', item['id'])])
        nav = []
        if page > 1:
            nav.append(button('‹', 'page', page - 1))
        if page * 8 < len(form[field]):
            nav.append(button('›', 'page', page + 1))
        if nav:
            rows.append(nav)
        rows.append([button('Назад к выбору', 'stage', 'students' if field == 'students' else 'bank')])
    else:
        title = 'Новая домашняя работа'
        rows.append([button(('✓ ' if form['hard'] else '') + 'Закрыть сдачу после срока', 'hard')])
        rows.append([button('Ввести данные работы', 'details'), button('К заданиям', 'stage', 'bank')])
    lines = [f'<b>{title}</b>', f'Ученики: {len(form["students"])} · Задания: {len(form["tasks"])}']
    if notice:
        lines.append(escape(notice))
    if form['search']:
        lines.append('Поиск · ' + escape(form['search']))
    if not rows:
        lines.append('Ничего не найдено.')
    rows.append([_button('Отмена', 'v3:work:familycancel')])
    return await render_screen(update, '\n'.join(lines), InlineKeyboardMarkup(rows))


async def handle(update, user, role, saved):
    from app.telegram.v3.screens.workspace import _button

    _check(user, role)
    form, op, value = saved['assignment_form'], saved['assignment_op'], saved.get('value')
    if op == 'preview':
        from app.assignments.telegram_builder import _allowed, _task
        from app.models import Tasks, db
        from app.telegram.v3.screens.workspace import _put
        task = db.session.get(Tasks, value)
        if not _allowed(user, task):
            raise WorkspaceError('task_not_found', 404)
        item = _task(task)
        pick = _put(user, role, {'assignment_form': form, 'assignment_op': 'pick',
                                 'value': {'id': item['id'], 'title': item['title']}}, ttl=600)
        back = _put(user, role, {'assignment_form': form, 'assignment_op': 'back'}, ttl=600)
        return await render_screen(update, '<b>' + escape(item['title']) + '</b>\n' + escape(item['text']),
            InlineKeyboardMarkup([[_button('Выбрать или убрать', 'v3:work:assign:' + pick)],
                                  [_button('Назад', 'v3:work:assign:' + back)]]))
    if op in {'search', 'scores', 'details'}:
        if op == 'scores' and not form['tasks']:
            raise WorkspaceError('invalid_assignment', 400)
        if op == 'details' and not (form['students'] and form['tasks']):
            raise WorkspaceError('invalid_assignment', 400)
        state = {'purpose': 'assignment_form', 'user_id': user.id, 'role': role, 'form': form, 'input': op}
        _call(lambda: _client().setex(_key('search', str(update.effective_chat.id)), 600, json.dumps(state)))
        if op == 'search':
            prompt = 'Введите поисковый запрос.'
        elif op == 'scores':
            lines = [f'{i}. {t["title"]} · {t["score"]}' for i, t in enumerate(form['tasks'], 1)]
            prompt = 'Введите номера и баллы через запятую, например 1=2, 2=3.\n' + '\n'.join(lines)
        else:
            prompt = (f'Введите название, дату и время пояса {effective_timezone_name(user)}. '
                      'Каждое с новой строки. Третья строка и далее — необязательное описание.\n'
                      'Формат времени — ГГГГ-ММ-ДД ЧЧ:ММ. При повторе местного времени добавьте 0 или 1.')
        return await render_screen(update, escape(prompt), InlineKeyboardMarkup([
            [_button('Отмена', 'v3:work:familycancel')]]))
    if op == 'pick':
        stage = form['stage']
        if stage == 'templates':
            tasks = workspace_read(user, role, 'homework', {'mode': 'template', 'template_id': value['id']})['items']
            combined = {t['id']: t for t in form['tasks']}
            for t in tasks:
                combined.setdefault(t['id'], {'id': t['id'], 'title': t['title'], 'score': 1})
            if len(combined) > 100:
                raise WorkspaceError('invalid_assignment', 400)
            form = {**form, 'tasks': list(combined.values()), 'stage': 'bank', 'page': 1, 'search': ''}
        else:
            field, limit = ('students', 50) if stage == 'students' else ('tasks', 100)
            selected = form[field]
            if any(t['id'] == value['id'] for t in selected):
                selected = [t for t in selected if t['id'] != value['id']]
            elif len(selected) < limit:
                selected = [*selected, {**value, **({'score': 1} if field == 'tasks' else {})}]
            else:
                raise WorkspaceError('invalid_assignment', 400)
            form = {**form, field: selected}
    elif op == 'stage':
        form = {**form, 'stage': value, 'page': 1, 'search': ''}
    elif op == 'page':
        form = {**form, 'page': value}
    elif op == 'clear':
        form = {**form, 'page': 1, 'search': ''}
    elif op == 'remove':
        field = 'students' if form['stage'] == 'chosen_students' else 'tasks'
        form = {**form, field: [item for item in form[field] if item['id'] != value]}
        form['page'] = min(form['page'], max(1, (len(form[field]) + 7) // 8))
    elif op == 'back':
        pass
    elif op == 'hard':
        form = {**form, 'hard': not form['hard']}
    else:
        raise WorkspaceError('screen_expired', 404)
    return await show(update, user, role, form)


async def receive(update, user, role, saved):
    from app.telegram.v3.screens.workspace import _button, _put

    _check(user, role)
    form, kind = saved['form'], saved['input']
    text = (update.effective_message.text or '').strip()
    try:
        if kind == 'search':
            if not 1 <= len(text) <= 80:
                raise ValueError()
            return await show(update, user, role, {**form, 'search': text, 'page': 1})
        if kind == 'scores':
            tasks = [dict(t) for t in form['tasks']]
            updates = set()
            for pair in text.split(','):
                index, score = (int(v.strip()) for v in pair.split('='))
                if not 1 <= index <= len(tasks) or not 1 <= score <= 100 or index in updates:
                    raise ValueError()
                updates.add(index)
                tasks[index - 1]['score'] = score
            return await show(update, user, role, {**form, 'tasks': tasks})
        lines = text.splitlines()
        if len(lines) < 2 or not 1 <= len(lines[0].strip()) <= 200:
            raise ValueError()
        parts = lines[1].strip().split()
        if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] not in ('0', '1')):
            raise ValueError()
        fold = int(parts[2]) if len(parts) == 3 else None
        stamp = datetime.strptime(' '.join(parts[:2]), '%Y-%m-%d %H:%M')
        zone = effective_timezone_name(user)
        if parse_local_to_utc(stamp.date().isoformat(), stamp.strftime('%H:%M'), zone,
                              fold=fold, ambiguous_policy='reject') <= utc_now():
            raise ValueError()
        description = '\n'.join(lines[2:]).strip()
        if len(description) > 10000:
            raise ValueError()
    except (ValueError, TypeError):
        _call(lambda: _client().setex(_key('search', str(update.effective_chat.id)), 600, json.dumps(saved)))
        await render_screen(update, 'Проверьте формат, дату, время и указанные значения. Попробуйте ещё раз.',
                            InlineKeyboardMarkup([[_button('Отмена', 'v3:work:familycancel')]]))
        return True
    data = {'title': lines[0].strip(), 'date': stamp.date().isoformat(), 'time': stamp.strftime('%H:%M'),
            'description': description, 'fold': fold, 'hard_deadline': form['hard'],
            'student_ids': [s['id'] for s in form['students']],
            'tasks': [{'id': t['id'], 'max_score': t['score']} for t in form['tasks']],
            'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)}
    token = _put(user, role, {'action': 'work.create', 'data': data, 'assignment_form': form}, ttl=600)
    summary = (f'<b>Назначить работу?</b>\n{escape(data["title"])}\n'
               f'{data["date"]} {data["time"]} · {escape(zone)}\n'
               f'Ученики: {len(data["student_ids"])} · Задания: {len(data["tasks"])}')
    summary += '\n' + escape(', '.join(s['title'] for s in form['students'][:8]))
    summary += '\n' + escape(', '.join(t['title'] for t in form['tasks'][:8]))
    if form['hard']:
        summary += '\nСдача закроется после срока.'
    if description:
        summary += '\n' + escape(description[:700])
    await render_screen(update, summary, InlineKeyboardMarkup([
        [_button('Подтвердить', 'v3:work:do:' + token)], [_button('Отмена', 'v3:work:familycancel:' + token)]]))
    return True


async def start_deadline(update, user, role, assignment_id, expected):
    from app.assignments.telegram_deadline import target
    from app.telegram.v3.screens.workspace import _button
    from app.utils.timezone import format_utc_iso_z

    assignment = target(user, role, assignment_id)
    if format_utc_iso_z(assignment.deadline) != expected:
        raise WorkspaceError('conflict', 409)
    saved = {'purpose': 'assignment_deadline', 'user_id': user.id, 'role': role,
             'id': assignment_id, 'expected_deadline': expected}
    _call(lambda: _client().setex(_key('search', str(update.effective_chat.id)), 600, json.dumps(saved)))
    prompt = (f'Новый срок для всех получателей · {effective_timezone_name(user)}\n'
              'Введите ГГГГ-ММ-ДД ЧЧ:ММ. При повторе местного времени добавьте 0 или 1.')
    return await render_screen(update, escape(prompt), InlineKeyboardMarkup([
        [_button('Отмена', 'v3:work:familycancel')]]))


async def receive_deadline(update, user, role, saved):
    from app.assignments.telegram_deadline import parse_deadline, target
    from app.telegram.v3.screens.workspace import _button, _put
    from app.utils.timezone import format_utc_iso_z

    assignment = target(user, role, saved['id'])
    if format_utc_iso_z(assignment.deadline) != saved['expected_deadline']:
        raise WorkspaceError('conflict', 409)
    try:
        parts = (update.effective_message.text or '').strip().split()
        if len(parts) not in (2, 3) or (len(parts) == 3 and parts[2] not in ('0', '1')):
            raise ValueError()
        fold = int(parts[2]) if len(parts) == 3 else None
        parse_deadline(user, parts[0], parts[1], fold)
    except (ValueError, TypeError):
        _call(lambda: _client().setex(_key('search', str(update.effective_chat.id)), 600, json.dumps(saved)))
        await render_screen(update, 'Проверьте дату и время. Введите ГГГГ-ММ-ДД ЧЧ:ММ.',
                            InlineKeyboardMarkup([[_button('Отмена', 'v3:work:familycancel')]]))
        return True
    data = {'id': saved['id'], 'expected_deadline': saved['expected_deadline'], 'date': parts[0],
            'time': parts[1], 'fold': fold, 'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)}
    token = _put(user, role, {'action': 'work.deadline.update', 'data': data}, ttl=600)
    await render_screen(update, f'Изменить срок для всех получателей?\n{parts[0]} {parts[1]} · '
                        + escape(effective_timezone_name(user)), InlineKeyboardMarkup([
                            [_button('Подтвердить', 'v3:work:do:' + token)],
                            [_button('Отмена', 'v3:work:familycancel:' + token)]]))
    return True
