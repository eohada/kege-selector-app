"""Confirmed lesson creation and rescheduling in the Telegram conversation."""
from datetime import date, datetime, timedelta
import json
import secrets

from telegram import InlineKeyboardMarkup

from app.auth.rbac_utils import has_permission
from app.models import Student, db
from app.telegram.application import _student_ids_for_context
from app.telegram.sessions import _call, _client, _key
from app.telegram.workspace import WorkspaceError, sections_for, workspace_read
from app.telegram.v3.ui import escape, render_screen
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import utc_now


def _check(user, role, state):
    if role not in {'teacher', 'tutor'} or 'schedule' not in sections_for(user, role):
        raise WorkspaceError('lesson_forbidden')
    if state['kind'] == 'create':
        if not has_permission(user, 'lesson.create'):
            raise WorkspaceError('lesson_forbidden')
        sid = state.get('student_id')
        if sid not in _student_ids_for_context(user, 'teacher'):
            raise WorkspaceError('student_not_found', 404)
        student = db.session.get(Student, sid)
        if not student:
            raise WorkspaceError('student_not_found', 404)
        directions = workspace_read(user, role, 'schedule', {'mode': 'directions', 'student_id': sid})['directions']
        return student.name, directions
    detail = workspace_read(user, role, 'entity_detail', {'kind': 'schedule', 'id': state.get('id')})
    if not detail.get('can_edit') or detail['status'] != 'planned' or detail['starts_at'] != state.get('expected_start'):
        raise WorkspaceError('schedule_conflict', 409)
    return detail.get('topic') or 'Урок', []


async def start(update, user, role, state, *, page=1):
    from app.telegram.v3.screens.workspace import _button, _put

    label, directions = _check(user, role, state)
    if state['kind'] == 'create':
        if not directions:
            raise WorkspaceError('invalid_subject', 400)
        if len(directions) == 1:
            state = {**state, 'course_key': directions[0]['key']}
        elif not state.get('course_key'):
            size = 8
            page = max(1, min(int(page), (len(directions) + size - 1) // size))
            rows = []
            for direction in directions[(page - 1) * size:page * size]:
                token = _put(user, role, {'lesson_form': {**state, 'course_key': direction['key']}})
                rows.append([_button(direction['label'], 'v3:work:lessondir:' + token)])
            links = []
            for title, number in [('‹', page - 1), ('›', page + 1)]:
                if 1 <= number <= (len(directions) + size - 1) // size:
                    token = _put(user, role, {'lesson_form': state, 'page': number})
                    links.append(_button(title, 'v3:work:lessondir:' + token))
            if links:
                rows.append(links)
            return await render_screen(update, '<b>Направление урока</b>\nУченик · ' + escape(label),
                                       InlineKeyboardMarkup(rows))
        if state['course_key'] not in {d['key'] for d in directions}:
            raise WorkspaceError('invalid_subject', 400)
    chat = update.effective_chat.id
    saved = {'purpose': 'lesson_form', 'user_id': user.id, 'role': role, 'form': state}
    _call(lambda: _client().setex(_key('search', str(chat)), 600, json.dumps(saved)))
    zone = effective_timezone_name(user)
    prompt = (f'<b>Перенос урока</b>\n{escape(label)}\nВведите дату и время · {escape(zone)}\nГГГГ-ММ-ДД ЧЧ:ММ'
              if state['kind'] == 'move' else
              f'<b>Новый урок</b>\nУченик · {escape(label)}\nВведите одним сообщением · {escape(zone)}\n'
              'Первая строка — ГГГГ-ММ-ДД ЧЧ:ММ\nВторая — длительность в минутах\nТретья — тема урока\n'
              'Четвёртая необязательна — еженедельно [до ГГГГ-ММ-ДД]')
    return await render_screen(update, prompt + '\nДля отмены используйте /cancel.',
        InlineKeyboardMarkup([[_button('Отмена', 'v3:work:familycancel')]]))


async def receive(update, user, role, saved):
    from app.schedule.telegram_commands import _wall_time
    from app.telegram.v3.screens.workspace import _button, _put

    state = saved['form']
    label, directions = _check(user, role, state)
    if state['kind'] == 'create' and state.get('course_key') not in {d['key'] for d in directions}:
        raise WorkspaceError('invalid_subject', 400)
    lines = (update.effective_message.text or '').strip().splitlines()
    try:
        if not lines or (state['kind'] == 'move' and len(lines) != 1) or (
                state['kind'] == 'create' and len(lines) not in (3, 4)):
            raise ValueError()
        stamp = datetime.strptime(lines[0].strip(), '%Y-%m-%d %H:%M')
        payload = {'local_date': stamp.date().isoformat(), 'local_time': stamp.strftime('%H:%M')}
        instant = _wall_time(payload, effective_timezone_name(user))
        if not utc_now() < instant <= utc_now() + timedelta(days=366):
            raise ValueError()
        if state['kind'] == 'create':
            duration = int(lines[1].strip())
            topic = lines[2].strip()
            if not 15 <= duration <= 360 or not 1 <= len(topic) <= 200:
                raise ValueError()
            payload.update(student_id=state['student_id'], course_key=state['course_key'], duration=duration, topic=topic)
            if len(lines) == 4:
                repeat = lines[3].strip().lower().split()
                if repeat != ['еженедельно']:
                    if len(repeat) != 3 or repeat[:2] != ['еженедельно', 'до']:
                        raise ValueError()
                    end = date.fromisoformat(repeat[2])
                    if not stamp.date() <= end <= stamp.date() + timedelta(days=366):
                        raise ValueError()
                    payload['end_date'] = end.isoformat()
                payload['recurring'] = True
        else:
            payload.update(id=state['id'], expected_start=state['expected_start'])
    except (ValueError, TypeError):
        _call(lambda: _client().setex(_key('search', str(update.effective_chat.id)), 600, json.dumps(saved)))
        await render_screen(update, 'Проверьте дату и время в формате ГГГГ-ММ-ДД ЧЧ:ММ. Для создания укажите '
                            'длительность от 15 до 360 минут, тему и при необходимости повторение. '
                            'Для отмены используйте /cancel.', InlineKeyboardMarkup([
                                [_button('Отмена', 'v3:work:familycancel')]]))
        return True
    payload.update(confirmed=True, idempotency_key=secrets.token_urlsafe(24))
    action = 'lesson.create' if state['kind'] == 'create' else 'lesson.reschedule'
    token = _put(user, role, {'action': action, 'data': payload}, ttl=600)
    summary = [f'<b>{"Запланировать урок" if state["kind"] == "create" else "Перенести урок"}?</b>',
               escape(label), f'{payload["local_date"]} {payload["local_time"]} · {escape(effective_timezone_name(user))}']
    if state['kind'] == 'create':
        direction = next(d['label'] for d in directions if d['key'] == state['course_key'])
        summary.extend([escape(direction), escape(payload['topic']), f'{payload["duration"]} мин.'])
        if payload.get('recurring'):
            summary.append('Еженедельно' + (' до ' + payload['end_date'] if payload.get('end_date') else ''))
    await render_screen(update, '\n'.join(summary), InlineKeyboardMarkup([
        [_button('Подтвердить', 'v3:work:do:' + token)], [_button('Отмена', 'v3:work:familycancel:' + token)]]))
    return True
