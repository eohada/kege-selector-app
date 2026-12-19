"""Telegram screens backed by the same scoped workspace as the Mini App."""
from __future__ import annotations

import json
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

from app.telegram.sessions import _call, _client, _key
from app.telegram.v3.context import get_active_context
from app.telegram.v3.navigation import HOME, send_temporary_card
from app.telegram.v3.ui import escape, get_mini_app_url, render_screen
from app.telegram.workspace import WorkspaceError, sections_for, workspace_command, workspace_read
from app.telegram.dashboard import status_label
from app.utils.timezone import to_viewer_tz, to_utc_instant, utc_now
from zoneinfo import ZoneInfo
from app.telegram.v3.ui import MONTHS_RU

LABELS = {'schedule': 'Расписание', 'students': 'Ученики', 'homework': 'Домашние задания',
          'review': 'Проверка', 'progress': 'Прогресс', 'materials': 'Материалы', 'finance': 'Баланс',
          'tasks': 'Личные задачи', 'children': 'Дети', 'family_comments': 'Комментарии для семьи', 'users': 'Пользователи', 'problems': 'Обращения',
          'metrics': 'Показатели', 'notifications': 'Уведомления', 'delivery_history': 'Доставка Telegram', 'settings': 'Настройки',
          'moderation': 'Модерация', 'activity': 'Журнал событий', 'support': 'Поддержка'}
ROLES = {'teacher': 'Преподаватель', 'tutor': 'Преподаватель', 'student': 'Ученик',
         'parent': 'Родитель', 'admin': 'Администратор', 'creator': 'Создатель'}


def _put(user, role, value, *, ttl=86400):
    token = secrets.token_urlsafe(12)
    data = json.dumps({'user_id': user.id, 'role': role, **value}, separators=(',', ':'))
    _call(lambda: _client().setex(_key('screen', token), ttl, data))
    return token


def _get(user, role, token):
    if not isinstance(token, str) or len(token) != 16:
        raise WorkspaceError('screen_expired', 404)
    raw = _call(lambda: _client().get(_key('screen', token)))
    value = json.loads(raw) if raw else None
    if not value or value.get('user_id') != user.id or value.get('role') != role:
        raise WorkspaceError('screen_expired', 404)
    return value


def _button(text, route):
    return InlineKeyboardButton(str(text), callback_data=route)


def _when(value, zone, duration=None):
    instant = to_utc_instant(value)
    local = to_viewer_tz(instant, zone) if instant else None
    if not local:
        return ''
    today = utc_now().astimezone(local.tzinfo).date()
    difference = (local.date() - today).days
    day = 'Сегодня' if difference == 0 else 'Завтра' if difference == 1 else 'Вчера' if difference == -1 else f'{local.day} {MONTHS_RU[local.month]}'
    time = local.strftime('%H:%M')
    if duration:
        end = to_viewer_tz(instant + timedelta(minutes=duration), zone)
        time += '–' + end.strftime('%H:%M')
    return f'{day}, {time}'


def _lesson_lines(item, zone):
    return [f'<b>{escape(item.get("title") or "Занятие")}</b>',
            escape(_when(item.get('starts_at'), zone, item.get('duration'))),
            escape(' · '.join(filter(None, (item.get('subject'), item.get('participant')))))]


def _app_button(role, section='home', item=None, child_id=None):
    base = get_mini_app_url()
    if not base.startswith('https://'):
        return None
    args = {'context': role, 'section': section}
    if child_id:
        args['child_id'] = child_id
    if item and section == 'children':
        args.update(section='finance' if item.get('badge') == 'financial_only' else 'schedule', child_id=item['id'])
    elif item and item.get('submission_id'):
        args.update({k: item[k] for k in ('submission_id', 'student_id') if item.get(k)})
        args['assignment_id'] = item.get('assignment_id') or item['id']
        if section == 'progress':
            args['section'] = 'homework'
    elif item and section == 'tasks':
        args['task_id'] = item['id']
    elif item and section != 'delivery_history':
        args['item_id'] = item['id']
    return InlineKeyboardButton('Открыть кабинет', web_app=WebAppInfo(url=base + '?' + urlencode(args)))


def _clean_label(value):
    import re
    text = str(value or '').strip()
    text = re.sub(r'\s*[\(\[]QA[\)\]]\s*', ' ', text)
    text = re.sub(r'\s+QA\s*$', '', text)
    text = re.sub(r'\s{2,}', ' ', text).strip()
    return text


def _short(text, limit=30):
    text = _clean_label(text)
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + '…'


def _fmt_pct(value):
    if value is None:
        return ''
    try:
        num = float(value)
        return f'{int(num)}%' if num.is_integer() else f'{num:.1f}%'
    except (TypeError, ValueError):
        return f'{value}%'


def _short_day(value, zone):
    instant = to_utc_instant(value)
    local = to_viewer_tz(instant, zone) if instant else None
    if not local:
        return ''
    today = utc_now().astimezone(local.tzinfo).date()
    diff = (local.date() - today).days
    if diff == 0:
        return 'Сегодня'
    if diff == 1:
        return 'Завтра'
    if diff == -1:
        return 'Вчера'
    short_months = ('', 'янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек')
    return f'{local.day} {short_months[local.month]}'


def _item_button_label(item, section, zone):
    title = _clean_label(item.get('title') or 'Запись')
    if section == 'schedule' and item.get('starts_at'):
        instant = to_utc_instant(item['starts_at'])
        local = to_viewer_tz(instant, zone) if instant else None
        if local:
            prefix = f'{_short_day(item["starts_at"], zone)} {local.strftime("%H:%M")}'
            avail = max(8, 30 - len(prefix) - 3)
            return f'{prefix} · {_short(title, avail)}'
    if section == 'homework':
        if item.get('deadline'):
            dl = f'до {_short_day(item["deadline"], zone)}'
            avail = max(8, 30 - len(dl) - 3)
            return f'{_short(title, avail)} · {dl}'
        if item.get('percentage') is not None:
            pct = _fmt_pct(item['percentage'])
            avail = max(8, 30 - len(pct) - 3)
            return f'{_short(title, avail)} · {pct}'
    if section == 'progress' and item.get('percentage') is not None:
        pct = _fmt_pct(item['percentage'])
        avail = max(8, 30 - len(pct) - 3)
        return f'{_short(title, avail)} · {pct}'
    return _short(title, 30)


def _footer(rows, role, section='home', item=None, child_id=None, back_cb='v3:nav:back'):
    app = _app_button(role, section, item, child_id)
    if app and section in {'schedule', 'homework', 'progress', 'materials', 'finance', 'tasks', 'support', 'review', 'students'}:
        rows.append([app])
    if back_cb:
        rows.append([_button('← Назад', back_cb), _button('Главная', HOME)])
    else:
        rows.append([_button('Главная', HOME)])
    return InlineKeyboardMarkup(rows)


def _compact(buttons):
    rows, pending = [], None
    for button in buttons:
        if len(button.text) > 22:
            if pending:
                rows.append([pending])
                pending = None
            rows.append([button])
        elif pending:
            rows.append([pending, button])
            pending = None
        else:
            pending = button
    if pending:
        rows.append([pending])
    return rows


def _section_button(section, label=None):
    route = ('v3:set:home' if section == 'settings' else 'v3:work:support:1' if section == 'support'
             else f'v3:work:list:{section}:1')
    return _button(label or LABELS.get(section, section), route)


async def show_home(update, user, role):
    view = workspace_read(user, role, 'home', {})
    dashboard = view['dashboard']
    premium, zone = dashboard.get('premium', {}), view['timezone']
    name = escape(_clean_label(view.get("name") or ""))
    greeting = f'Привет, {name}!' if (role == 'student' and name) else (f'Кабинет · {name}' if name else 'Кабинет')
    lessons = premium.get('today_lessons', [])
    next_lesson = next((l for l in lessons if l.get('badge') == 'in_progress'), None)
    next_lesson = next_lesson or next((l for l in premium.get('lessons', [])
                                       if l.get('badge') not in {'cancelled', 'canceled_student', 'missed', 'completed'}), None)

    summary_lines = []
    if premium.get('child'):
        summary_lines.append(f'Семья: <b>{escape(premium["child"]["name"])}</b>')
    if next_lesson:
        l_when = escape(_when(next_lesson.get('starts_at'), zone, next_lesson.get('duration')))
        l_title = escape(_clean_label(next_lesson.get('title') or 'Занятие'))
        summary_lines.append(f'Ближайший урок: <b>{l_when}</b>\n{l_title}')
    elif 'lessons' in premium:
        summary_lines.append('Ближайший урок: пока не запланирован')

    if role == 'student':
        student_sections = set(view.get('sections') or [])
        today_local = utc_now().astimezone(ZoneInfo(zone)).date() if zone else utc_now().date()
        date_line = f'{today_local.day} {MONTHS_RU[today_local.month]}'
        s_lines = []
        if next_lesson:
            l_when = escape(_when(next_lesson.get('starts_at'), zone, next_lesson.get('duration')))
            l_title = escape(_clean_label(next_lesson.get('title') or 'Занятие'))
            l_extra = ' · '.join(filter(None, (_clean_label(next_lesson.get('subject')), _clean_label(next_lesson.get('participant')))))
            s_lines.append(f'📅 <b>Ближайший урок:</b> {l_when}\n{l_title}' + (f'\n<i>{escape(l_extra)}</i>' if l_extra else ''))
        elif 'lessons' in premium:
            today_had_lessons = bool(premium.get('today_lessons'))
            msg = 'на сегодня уроков больше нет' if today_had_lessons else 'ближайших занятий пока нет'
            s_lines.append(f'📅 <b>Уроки:</b> {msg}')
        work_items = premium.get('work') or []
        if work_items:
            w = work_items[0]
            w_line = f'📝 <b>Задания:</b> {len(work_items)} в работе · {_short(w.get("title"), 26)}'
            if w.get('deadline'):
                w_line += f' (до {escape(_short_day(w["deadline"], zone))})'
            s_lines.append(w_line)
        elif 'homework' in student_sections:
            s_lines.append('📝 <b>Задания:</b> всё выполнено')
        if premium.get('balance') is not None:
            bal = premium['balance']
            bal_word = 'урок' if abs(bal) % 10 == 1 and abs(bal) % 100 != 11 else ('урока' if 2 <= abs(bal) % 10 <= 4 and not 11 <= abs(bal) % 100 <= 19 else 'уроков')
            s_lines.append(f'💳 <b>Баланс:</b> {bal} {bal_word}')
        prog = premium.get('progress') or {}
        xp_entries = prog.get('experience') or []
        weeks = prog.get('weeks') or []
        recent_avg = weeks[-1].get('average') if weeks else None
        prog_parts = []
        if xp_entries:
            prog_parts.append(f'Уровень {xp_entries[0]["level"]} ({xp_entries[0]["xp"]} XP)')
        if recent_avg is not None:
            prog_parts.append(f'средний балл {_fmt_pct(recent_avg)}')
        if prog_parts:
            s_lines.append('📊 <b>Прогресс:</b> ' + ' · '.join(prog_parts))

        lines = [f'👋 <b>{greeting}</b>\n<i>{escape(date_line)}</i>', '', '<blockquote>' + '\n\n'.join(s_lines) + '</blockquote>']
        rows = []
        app = _app_button(role, child_id=dashboard.get('child_id'))
        if app:
            rows.append([InlineKeyboardButton('✨ Открыть кабинет', web_app=app.web_app)])
        direct_pairs = [
            (('schedule', '📅 Расписание'), ('homework', '📝 Задания')),
            (('progress', '📊 Прогресс'), ('finance', '💳 Баланс')),
            (('materials', '📚 Материалы'), ('tasks', '✅ Задачи')),
            (('support', '💬 Поддержка'), ('settings', '⚙️ Настройки')),
        ]
        for pair in direct_pairs:
            row_btns = [_section_button(sec, lbl) for sec, lbl in pair if sec in student_sections]
            if row_btns:
                rows.append(row_btns)
        if len(view.get('contexts') or []) > 1:
            rows.append([_button('🔄 Сменить роль', 'v3:ctx:menu')])
        return await render_screen(update, '\n'.join(lines), InlineKeyboardMarkup(rows))

    # Non-student roles keep clean blockquote layout with real labels
    lines = [f'<b>{greeting}</b>']
    if summary_lines:
        lines.extend(['', '<blockquote>' + '\n'.join(summary_lines) + '</blockquote>'])
    if role in {'teacher', 'tutor'} and premium.get('review'):
        lines.extend(['', '<b>Ждут проверки</b>'])
        lines.extend('• ' + escape(_clean_label(w['title'])) + (' · ' + escape(w['subtitle']) if w.get('subtitle') else '')
                     for w in premium['review'][:3])
    facts = dashboard.get('facts') or []
    if facts:
        lines.extend(['', '<b>Коротко о главном</b>'])
        lines.extend(f'{escape(f["label"])}: <b>{escape(str(f["value"]))}</b>' for f in facts[:5])
    if role in {'admin', 'creator'}:
        for block in dashboard['blocks'][:3]:
            if block.get('section') not in {'problems', 'moderation', 'activity'}:
                continue
            lines.extend(['', f'<b>{escape(block["title"])}</b>', *(escape(line[:220]) for line in block['lines'])])
    primary = dashboard.get('primary')
    rows = []
    app = _app_button(role, child_id=dashboard.get('child_id'))
    if app:
        rows.append([InlineKeyboardButton('✨ Открыть кабинет', web_app=app.web_app)])
    if primary:
        if primary.get('item'):
            item = primary['item']
            token = _put(user, role, {'section': 'homework', 'search': '', 'period': 'week',
                'status': 'active', 'page_size': 6, 'page': 1, 'item_id': item['id'],
                'submission_id': item['submission_id']})
            rows.append([_button(primary['label'], 'v3:work:item:' + token)])
        else:
            rows.append([_section_button(primary['section'], primary['label'])])
    rows.extend(_compact([_section_button(s) for s in dashboard['menu'] if not primary or s != primary['section']]))
    if dashboard['more']:
        rows.append([_button('Ещё', 'v3:work:more')])
    if len(view.get('contexts') or []) > 1:
        rows.append([_button('Сменить роль', 'v3:ctx:menu')])
    await render_screen(update, '\n'.join(lines), InlineKeyboardMarkup(rows))


async def show_more(update, user, role):
    dashboard = workspace_read(user, role, 'home', {})['dashboard']
    more_items = dashboard.get('more') or []
    rows = _compact([_section_button(s) for s in more_items])
    names = ', '.join(LABELS.get(s, s) for s in more_items)
    text = f'<b>Ещё разделы</b>\n\n<blockquote>{escape(names or "Дополнительных разделов пока нет.")}</blockquote>'
    await render_screen(update, text, _footer(rows, role))


def _item_description(item, section, zone):
    parts = []
    if section == 'schedule':
        if item.get('starts_at'):
            parts.append(_when(item['starts_at'], zone, item.get('duration')))
        parts.extend([item.get('participant'), item.get('subject'),
                      str(item['duration']) + ' мин' if item.get('duration') else None])
    else:
        parts.append(item.get('subtitle'))
        if item.get('deadline'):
            parts.append('До ' + _when(item['deadline'], zone).lower())
        if section in {'homework', 'review'} and item.get('total_tasks'):
            parts.append(f"Выполнено {item['completed_tasks']} из {item['total_tasks']}")
        if section == 'students':
            if item.get('next_lesson_date'):
                parts.append('Занятие ' + _when(item['next_lesson_date'], zone))
                parts.append(item.get('next_lesson_topic'))
            else:
                parts.append('Нет ближайшего занятия')
            parts.append(f"В работе {item.get('active_assignments', 0)} · на проверке {item.get('in_review', 0)}")
        if item.get('percentage') is not None:
            parts.append(_fmt_pct(item['percentage']))
    if item.get('badge'):
        raw_status = item['badge']
        label = 'Идёт сейчас' if section == 'schedule' and raw_status == 'in_progress' else status_label(raw_status)
        marker = {
            'completed': '🟢', 'COMPLETED': '🟢', 'GRADED': '🟢', 'CHECKED': '🟢', 'resolved': '🟢',
            'planned': '🟣', 'ASSIGNED': '🟣',
            'in_progress': '🟡', 'IN_PROGRESS': '🟡', 'SUBMITTED': '🟡', 'IN_REVIEW': '🟡', 'NEEDS_MANUAL_REVIEW': '🟡',
            'RETURNED': '🟠',
            'cancelled': '🔴', 'canceled_student': '🔴', 'missed': '🔴',
        }.get(raw_status, '')
        parts.append(f'{marker} {label}'.strip())
    return ' · '.join(dict.fromkeys(str(p) for p in parts if p))


async def show_filters(update, user, role, token):
    saved = _get(user, role, token)
    section = saved['section']
    data = workspace_read(user, role, section, {**saved, 'page_size': 6})

    def route(label, **changes):
        state = _put(user, role, {**saved, 'page': 1, **changes})
        selected = all(saved.get(key) == value for key, value in changes.items())
        return _button(('✓ ' if selected else '') + label, 'v3:work:result:' + state)

    buttons = []
    if section == 'schedule':
        buttons.extend(route(label, period=value) for value, label in
                       [('today', 'Сегодня'), ('tomorrow', 'Завтра'), ('week', 'Неделя'),
                        ('upcoming', 'Предстоящие'), ('history', 'История')])
    if section in {'homework', 'review'}:
        choices = [('all', 'Все'), ('review_pending', 'Сданы'), ('RETURNED', 'На доработке')]
        if section == 'homework':
            choices += [('active', 'В работе'), ('finished', 'Проверены')]
        buttons.extend(route(label, status=value) for value, label in choices)
    buttons.extend(route(option['label'], sort=option['value']) for option in data.get('sort_options', []))
    buttons.append(_button('Поиск', 'v3:work:find:' + token))
    await render_screen(update, '<b>Фильтры и поиск</b>', InlineKeyboardMarkup(_compact(buttons)))


async def show_list(update, user, role, section, page=1, *, search='', period='week', child_id=None, sort=None, status='all', notice=None):
    if (section not in sections_for(user, role) or section == 'settings'
            or section == 'delivery_history' and role in {'student', 'parent'}):
        raise WorkspaceError('section_forbidden')
    if role == 'parent' and child_id is None and section in {'schedule', 'homework', 'progress', 'finance', 'family_comments'}:
        from app.telegram.family_access import parent_students
        preferred = getattr(getattr(user, 'profile', None), 'telegram_selected_child_id', None)
        area = 'schedule' if section == 'schedule' else 'finance' if section == 'finance' else 'learning'
        if preferred and preferred not in parent_students(user, area):
            return await render_screen(update, 'Раздел недоступен для выбранного ребёнка.',
                _footer([[_section_button('children', 'Выбрать ребёнка')]], role))
        child_id = preferred
    state = {'section': section, 'search': search, 'period': period, 'child_id': child_id, 'sort': sort,
             'status': status, 'page_size': 6}
    data = workspace_read(user, role, section, {**state, 'page': page})
    lines = [f'<b>{escape(LABELS.get(section, section))}</b>']
    if notice:
        lines.append(escape(notice))
    if search:
        lines.append('Поиск: ' + escape(search))
    rows, buttons, previous_day = [], [], None
    from app.utils.datetime_utc import effective_timezone_name
    zone = effective_timezone_name(user)
    if section == 'progress' and data.get('summary'):
        summary = data['summary']
        recent = summary['weeks'][-1]
        prog_lines = ['<b>Твой прогресс</b>']
        if recent['average'] is not None:
            prog_lines.append(f'Средний балл за 7 дней: <b>{_fmt_pct(recent["average"])}</b>')
        if role == 'student':
            for entry in summary.get('experience', []):
                prog_lines.append(f'Уровень {entry["level"]} · {entry["xp"]} XP')
            achievements = summary.get('achievements', [])[:5]
            if achievements:
                prog_lines.append('Достижения: ' + escape(', '.join(_clean_label(a) for a in achievements)[:260]))
        for key, label in (('covered', 'Пройдено'), ('weak', 'Слабые навыки'), ('recommendations', 'Повторить')):
            entries = summary.get('topics', {}).get(key, [])[:3]
            if entries:
                prog_lines.append(label + ': ' + escape(', '.join(_clean_label(e['title']) for e in entries)[:260]))
        lines.extend(['', '<blockquote>' + '\n'.join(prog_lines) + '</blockquote>'])
        if data.get('items'):
            lines.extend(['', '<b>Проверенные работы</b>'])
    items = data.get('items') or []
    for index, item in enumerate(items, 1):
        if section == 'schedule' and item.get('starts_at'):
            local = to_viewer_tz(item['starts_at'], zone)
            day = f'{local.day} {MONTHS_RU[local.month]}' if local else ''
            if day != previous_day:
                lines.extend(['', f'<b>{escape(day)}</b>'])
                previous_day = day
        description = _item_description(item, section, zone)
        clean_title = _clean_label(item.get('title') or 'Запись')
        lines.extend(['', f'<b>{escape(clean_title)}</b>'])
        if description:
            lines.append(f'<i>{escape(description[:260])}</i>')
        token = _put(user, role, {**state, 'page': page, 'item_id': item['id'],
                                 'submission_id': item.get('submission_id')})
        buttons.append(_button(_item_button_label(item, section, zone), 'v3:work:item:' + token))
    # One full-width button per real item title for clean mobile tapping
    rows.extend([btn] for btn in buttons)
    if data.get('metrics'):
        m = data['metrics']
        current, previous = m['current'], m['previous']
        delta = current['completed_lessons'] - previous['completed_lessons']
        lines.extend(['', '<blockquote>'
                      f'Учеников: <b>{m["active_students"]}</b>\n'
                      f'Преподавателей: <b>{m["active_teachers"]}</b>\n'
                      f'Проведено за {m["days"]} дней: <b>{current["completed_lessons"]}</b> ({delta:+d})\n'
                      f'Запланировано: <b>{m["scheduled_lessons"]}</b>'
                      + (f'\nОткрытых обращений: <b>{m["open_support"]}</b>' if m.get('open_support') is not None else '')
                      + '</blockquote>'])
    if data.get('attendance'):
        a = data['attendance']
        lines.extend(['', '<blockquote>'
                      f'<b>Посещаемость за {a["days"]} дней</b>\n'
                      f'Проведено: {a["completed"]} · Пропущено: {a["missed"]}\n'
                      f'Отменено: {a["cancelled"]} · Не подтверждено: {a["unconfirmed"]}'
                      '</blockquote>'])
    if not items and not data.get('metrics') and not (section == 'progress' and data.get('summary')):
        lines.extend(['', '<i>Пока нет записей в этом разделе.</i>'])
    def result_route(**changes):
        token = _put(user, role, {**state, 'page': page, **changes})
        return 'v3:work:result:' + token
    pages = []
    if page > 1:
        pages.append(_button('‹ Назад', result_route(page=page-1)))
    if data.get('has_more'):
        pages.append(_button('Дальше ›', result_route(page=page+1)))
    if pages:
        rows.append(pages)
    if section == 'schedule' and data.get('can_create') and 'students' in sections_for(user, role):
        rows.append([_button('Создать урок · выбрать ученика', 'v3:work:list:students:1')])
    if section == 'homework' and data.get('can_create') and 'students' in sections_for(user, role):
        rows.append([_button('Создать работу', 'v3:work:assign')])
    if section == 'notifications' and 'settings' in sections_for(user, role):
        rows.append([_section_button('settings', 'Настройки уведомлений')])
    has_active_filter = bool(search) or (section == 'homework' and status != 'all') or (section == 'schedule' and period != 'week')
    if section != 'metrics' and (len(items) > 3 or data.get('has_more') or page > 1 or has_active_filter):
        target = _put(user, role, state)
        rows.append([_button('Фильтры и поиск', 'v3:work:filters:' + target)])
    await render_screen(update, '\n'.join(lines), _footer(rows, role, section, child_id=child_id))


async def show_item(update, user, role, token):
    saved = _get(user, role, token)
    section = saved['section']
    data = workspace_read(user, role, section, {'page': saved['page'], 'search': saved['search'],
                                               'period': saved['period'], 'child_id': saved.get('child_id'),
                                               'sort': saved.get('sort'), 'status': saved.get('status', 'all'),
                                               'page_size': saved.get('page_size', 25)})
    item = next((i for i in data.get('items', []) if i['id'] == saved['item_id']
                 and i.get('submission_id') == saved.get('submission_id')), None)
    if not item:
        raise WorkspaceError('screen_expired', 404)
    from app.utils.datetime_utc import effective_timezone_name
    lines = [f'<b>{escape(item.get("title"))}</b>']
    description = _item_description(item, section, effective_timezone_name(user))
    if description:
        lines.append(escape(description))
    if section in {'homework', 'review'}:
        detail = workspace_read(user, role, 'work_detail', {'assignment_id': item['id'],
            'submission_id': item.get('submission_id'), 'student_id': item.get('student_id')})
        if detail.get('description'):
            lines.append(escape(detail['description'][:700]))
        for task in detail.get('tasks', [])[:3]:
            lines.append('• ' + escape(task['text'][:250]))
    elif section in {'problems', 'moderation'}:
        detail = workspace_read(user, role, 'operation_detail', {'kind': section, 'id': item['id']})
        if detail.get('description'):
            lines.append(escape(detail['description'][:1200]))
        if section == 'problems':
            for reply in detail.get('replies', [])[-3:]:
                lines.extend(['', '<b>Ответ поддержки</b>' if reply['from_support'] else '<b>Автор обращения</b>',
                              escape(reply['body'][:400])])
    elif section == 'students':
        detail = workspace_read(user, role, 'entity_detail', {'kind': section, 'id': item['id']})
        lines.append('Проведено уроков: ' + str(detail['lessons']['completed']))
        if detail.get('published_average') is not None:
            lines.append('Средний результат: ' + str(detail['published_average']) + '%')
        if detail.get('progress'):
            weeks = detail['progress']['weeks']
            values = [str(w['average']) + '%' if w['average'] is not None else '—' for w in weeks]
            lines.append('Динамика за 4 недели: ' + ' → '.join(values))
    elif section == 'finance':
        detail = workspace_read(user, role, 'entity_detail', {'kind': section, 'id': item['id']})
        finance = detail['finance']
        lines.extend([f'Учтено за 30 дней: {finance["deducted_lessons"]} занятий',
                      f'План на 30 дней: {finance["upcoming_lessons"]} занятий, ориентировочно {finance["estimated_units"]} ед.'])
    elif section == 'schedule':
        detail = workspace_read(user, role, 'entity_detail', {'kind': section, 'id': item['id']})
        if detail.get('covered'):
            lines.append('Темы: ' + escape(', '.join(detail['covered'])[:500]))
        if detail.get('materials'):
            lines.append('Материалов: ' + str(len(detail['materials'])))
    rows = []
    if section == 'problems' and detail.get('can_manage'):
        rows.append([_button('Ответить пользователю', f'v3:work:supwrite:reply:{item["id"]}')])
        if detail.get('transitions'):
            rows.append([_button('Изменить статус', f'v3:work:supstatus:{item["id"]}')])
    if section in {'schedule', 'homework'}:
        category = 'lesson' if section == 'schedule' else 'homework'
        rows.append([_button('Сообщить о проблеме', 'v3:work:supwrite:' + category)])
    if section in {'homework', 'review'} and detail.get('can_edit_deadline'):
        token = _put(user, role, {'assignment_id': item['id'], 'expected_deadline': detail['deadline']}, ttl=600)
        rows.append([_button('Изменить срок', 'v3:work:deadlineedit:' + token)])
    if section == 'students' and role in {'teacher', 'tutor'} and detail.get('notes_version'):
        note = _put(user, role, {'student_id': item['id'], 'origin': token})
        rows.append([_button('Заметки об ученике', 'v3:work:noteedit:' + note)])
    if section == 'students' and role in {'teacher', 'tutor'} and 'schedule' in sections_for(user, role):
        from app.auth.rbac_utils import has_permission
        if has_permission(user, 'lesson.create'):
            token = _put(user, role, {'lesson_form': {'kind': 'create', 'student_id': item['id']}})
            rows.append([_button('Создать урок', 'v3:work:lessonnew:' + token)])
    if section == 'family_comments' and role in {'teacher', 'tutor'} and item.get('can_revoke'):
        action = _put(user, role, {'action': 'family_comment.revoke', 'data': {'id': item['id'],
            'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)}, 'prompt': 'Отозвать комментарий?'})
        rows.append([_button('Отозвать публикацию', 'v3:work:confirm:' + action)])
    if section == 'students' and role in {'teacher', 'tutor'} and 'family_comments' in sections_for(user, role):
        action = _put(user, role, {'student_id': item['id']}, ttl=300)
        rows.append([_button('Комментарий родителям', 'v3:work:familywrite:' + action)])
    if section == 'children' and role == 'parent':
        selected = _put(user, role, {'child_id': item['id']}, ttl=600)
        rows.append([_button('Выбрать ребёнка', 'v3:work:child:' + selected)])
        levels = {'full': ('schedule', 'homework', 'progress', 'finance', 'family_comments'),
                  'schedule_only': ('schedule',), 'financial_only': ('finance',)}
        for target in levels.get(item.get('badge'), ()):
            action = _put(user, role, {'section': target, 'page': 1, 'search': '',
                                      'period': 'week', 'child_id': item['id']})
            rows.append([_button(LABELS[target] + ' ребёнка', 'v3:work:result:' + action)])
    elif section == 'finance':
        kinds = [('lessons', 'История списаний'), ('upcoming', 'Предстоящие списания')]
        if role in {'student', 'parent'}:
            kinds.extend([('changes', 'Изменения баланса'), ('subscriptions', 'История тарифов')])
        for kind, label in kinds:
            action = _put(user, role, {'student_id': item['id'], 'kind': kind, 'page': 1, 'days': 30, 'origin': token})
            rows.append([_button(label, 'v3:work:finance:' + action)])
    elif section == 'tasks' and item.get('revision'):
        status = 'active' if item.get('badge') == 'completed' else 'completed'
        action = _put(user, role, {'action': 'task.update', 'data': {'id': item['id'],
                      'revision': item['revision'], 'status': status, 'confirmed': True}})
        rows.append([_button('Изменить статус', 'v3:work:confirm:' + action)])
    elif section == 'notifications' and not item.get('read'):
        action = _put(user, role, {'action': 'notification.read', 'data': {'id': item['id']}})
        rows.append([_button('Отметить прочитанным', 'v3:work:confirm:' + action)])
    elif section == 'schedule' and item.get('can_edit'):
        import secrets
        if item.get('badge') == 'planned':
            token = _put(user, role, {'lesson_form': {'kind': 'move', 'id': item['id'],
                                                      'expected_start': item['starts_at']}})
            rows.append([_button('Перенести урок', 'v3:work:lessonmove:' + token)])
        action = _put(user, role, {'action': 'lesson.cancel', 'data': {'id': item['id'],
            'expected_start': item['starts_at'], 'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)},
            'prompt': 'Отменить урок?'})
        rows.append([_button('Отменить урок', 'v3:work:confirm:' + action)])
    elif section == 'homework' and role == 'student':
        detail = workspace_read(user, role, 'work_detail', {'assignment_id': item['id'],
            'submission_id': item.get('submission_id'), 'student_id': item.get('student_id')})
        if detail.get('percentage') is not None:
            lines.append(f'Результат: <b>{_fmt_pct(detail["percentage"])}</b>')
        if detail.get('feedback'):
            lines.append('Комментарий преподавателя: <i>' + escape(_clean_label(detail['feedback'])[:400]) + '</i>')
        link = detail.get('url') or item.get('url')
        if link and str(link).startswith('https://'):
            rows.append([InlineKeyboardButton('Открыть задание на платформе', url=link)])
        else:
            lines.append('<i>Выполнить и сдать задание можно в личном кабинете на платформе BooStudy.</i>')
    await render_screen(update, '\n'.join(lines)[:3800], _footer(rows, role, section, item, saved.get('child_id')))


async def show_finance_history(update, user, role, token):
    from app.utils.datetime_utc import effective_timezone_name
    from app.utils.timezone import format_viewer_dt

    saved = _get(user, role, token)
    data = workspace_read(user, role, 'finance_history', saved)
    labels = {'lessons': 'История списаний', 'upcoming': 'Предстоящие списания',
              'changes': 'Изменения баланса', 'subscriptions': 'История тарифов'}
    lines = [f'<b>{labels[saved["kind"]]}</b> · {saved["page"]}']
    if saved['kind'] == 'upcoming':
        lines.append('Списание после подтверждения занятия.')
    if saved['kind'] == 'subscriptions':
        lines.append('Продление может обновлять запись тарифа. Запись не подтверждает оплату.')
    if saved['kind'] == 'changes':
        lines.append('По уведомлениям об изменениях. История может быть неполной.')
    for entry in data['items']:
        parts = [escape((entry['title'] or 'Занятие')[:60])]
        if entry.get('date'):
            parts.append(format_viewer_dt(entry['date'], effective_timezone_name(user)))
        if entry.get('units') is not None:
            parts.append(str(entry['units']) + ' ед.')
        if entry.get('delta'):
            parts.append('Изменение ' + entry['delta'])
        if entry.get('remaining') is not None:
            parts.append('Остаток ' + str(entry['remaining']))
        if entry.get('unlimited'):
            parts.append('Безлимитный тариф')
        lines.append(' · '.join(parts))
    if not data['items']:
        lines.append('За этот период записей нет.')
    def route(**changes):
        state = {k: saved[k] for k in ('student_id', 'kind', 'page', 'days', 'origin')}
        return 'v3:work:finance:' + _put(user, role, {**state, **changes})
    rows = [[_button(label, route(days=days, page=1)) for days, label in ((7, '7 дн.'), (30, '30 дн.'), (90, '90 дн.'))],
            [_button('Всё время', route(days='all', page=1))]]
    pages = []
    if saved['page'] > 1:
        pages.append(_button('‹', route(page=saved['page'] - 1)))
    if data['has_more']:
        pages.append(_button('›', route(page=saved['page'] + 1)))
    if pages:
        rows.append(pages)
    rows.append([_button('К балансу', 'v3:work:item:' + saved['origin'])])
    await render_screen(update, '\n'.join(lines)[:3800], _footer(rows, role, 'finance', {'id': saved['student_id']}))


async def show_digests(update, user, role):
    from app.telegram.digests import preferences
    labels = {'morning': 'Утренний план', 'evening': 'Итоги дня', 'weekly': 'Сводка за неделю'}
    lines, rows = ['<b>Расписание сводок</b>'], []
    for pref in preferences(user, role):
        label = labels[pref['period']]
        state = 'включено' if pref['enabled'] else 'выключено'
        lines.append(f'{label} · {pref["time"]} · {state}')
        token = _put(user, role, {'action': 'digest.preference', 'data': {**pref, 'enabled': not pref['enabled']},
                                 'prompt': f'Изменить настройку «{label}»?'})
        rows.append([_button(('Выключить ' if pref['enabled'] else 'Включить ') + label, 'v3:work:confirm:' + token)])
    await render_screen(update, '\n'.join(lines), _footer(rows, role, 'settings'))


async def show_priorities(update, user, role):
    from app.telegram.user_notify import priority_preferences
    labels = {'urgent': 'Срочные', 'normal': 'Обычные', 'informational': 'Информационные',
              'analytics': 'Аналитические', 'motivational': 'Мотивационные'}
    preferences = priority_preferences(user.id, 'teacher' if role == 'tutor' else role)
    rows = []
    for priority, label in labels.items():
        enabled = preferences[priority]
        token = _put(user, role, {'action': 'notification.priority',
            'data': {'priority': priority, 'enabled': not enabled},
            'prompt': f'Изменить доставку «{label}»?'})
        rows.append([_button(label + (' · вкл.' if enabled else ' · выкл.'), 'v3:work:confirm:' + token)])
    await render_screen(update, '<b>Приоритеты уведомлений</b>\nКритические события этим способом не отключаются.',
                        _footer(rows, role, 'settings'))


async def show_categories(update, user, role, category=None):
    settings = workspace_read(user, role, 'settings', {})
    categories = settings['categories']
    if category is None:
        rows = [[_button(f'{c["title"]} · {c["enabled_count"]}/{c["count"]}',
                         'v3:work:category:' + c['category'])] for c in categories]
        return await render_screen(update, '<b>Категории уведомлений</b>\nПоказаны необязательные события.',
                                   _footer(rows, role, 'settings'))
    selected = next((c for c in categories if c['category'] == category), None)
    if not selected:
        raise WorkspaceError('invalid_notification_category', 400)
    rows = []
    for enabled, label in ((True, 'Включить'), (False, 'Выключить')):
        token = _put(user, role, {'action': 'notification.category',
            'data': {'category': category, 'enabled': enabled},
            'prompt': f'{label} все необязательные события категории «{selected["title"]}»?'})
        rows.append([_button(label, 'v3:work:confirm:' + token)])
    rows.append([_button('К категориям', 'v3:work:categories')])
    return await render_screen(update, f'<b>{escape(selected["title"])}</b>\n'
                               f'Включено: {selected["enabled_count"]} из {selected["count"]}.',
                               _footer(rows, role, 'settings'))


async def handle(update, user, role, action, params):
    if action in {'support', 'supwrite', 'supsend', 'supdetail', 'supstatus', 'supstatuspick'}:
        from app.telegram.v3.screens import support
        return await support.handle(update, user, role, action, params)
    if action == 'deadlineedit' and params:
        from app.telegram.v3.screens import assignment_forms
        saved = _get(user, role, params[0])
        return await assignment_forms.start_deadline(update, user, role, saved['assignment_id'], saved['expected_deadline'])
    if action == 'assign':
        from app.telegram.v3.screens import assignment_forms
        if params:
            return await assignment_forms.handle(update, user, role, _get(user, role, params[0]))
        return await assignment_forms.show(update, user, role)
    if action in {'lessonnew', 'lessonmove', 'lessondir'} and params:
        from app.telegram.v3.screens import lesson_forms
        saved = _get(user, role, params[0])
        return await lesson_forms.start(update, user, role, saved['lesson_form'], page=saved.get('page', 1))
    if action == 'home':
        return await show_home(update, user, role)
    if action == 'more':
        return await show_more(update, user, role)
    if action == 'filters' and params:
        return await show_filters(update, user, role, params[0])
    if action == 'child' and params:
        from app.telegram.application import select_parent_child
        from app.telegram.v3 import navigation as nav
        saved = _get(user, role, params[0])
        if role != 'parent' or not select_parent_child(user, saved['child_id']):
            raise WorkspaceError('child_not_found', 404)
        chat = update.effective_chat.id
        intent = nav.set_intent(nav.Intent(chat, [HOME], nav.get_state(chat)))
        try:
            return await show_home(update, user, role)
        finally:
            nav.reset_intent(intent)
    if action == 'digests':
        return await show_digests(update, user, role)
    if action == 'priorities':
        return await show_priorities(update, user, role)
    if action == 'categories':
        return await show_categories(update, user, role)
    if action == 'category' and params:
        return await show_categories(update, user, role, params[0])
    if action == 'list' and len(params) >= 2:
        return await show_list(update, user, role, params[0], max(1, min(int(params[1]), 200)),
                               period=params[2] if len(params) > 2 else 'week')
    if action == 'result' and params:
        saved = _get(user, role, params[0])
        return await show_list(update, user, role, saved['section'], saved['page'],
                               search=saved.get('search', ''), period=saved.get('period', 'week'),
                               child_id=saved.get('child_id'), sort=saved.get('sort'), status=saved.get('status', 'all'))
    if action == 'item' and params:
        return await show_item(update, user, role, params[0])
    if action == 'finance' and params:
        return await show_finance_history(update, user, role, params[0])
    if action == 'noteedit' and params:
        from app.telegram.student_notes import read_notes
        saved = _get(user, role, params[0])
        notes = read_notes(user, role, saved['student_id'])
        if not notes['can_edit'] or len(notes['text']) > 3000:
            from app.telegram.deep_links import student as student_link
            link = student_link(saved['student_id'])
            rows = [[InlineKeyboardButton('Открыть профиль на сайте', url=link)]] if link and link.startswith('https://') else []
            return await render_screen(update, 'Длинные заметки доступны для редактирования в кабинете.',
                                       _footer(rows, role, 'students', {'id': saved['student_id']}))
        chat = update.effective_chat.id
        state = {'user_id': user.id, 'role': role, 'purpose': 'student_notes', **saved, 'version': notes['version']}
        _call(lambda: _client().setex(_key('search', str(chat)), 300, json.dumps(state)))
        current = escape(notes['text']) if notes['text'] else 'Заметок пока нет.'
        clear = _put(user, role, {'action': 'student.notes.update', 'data': {'student_id': saved['student_id'],
            'version': notes['version'], 'text': '', 'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)},
            'prompt': 'Удалить заметки об ученике?', 'return_student': saved['origin']})
        return await render_screen(update, '<b>Заметки об ученике</b>\n' + current +
            '\nВведите полный новый текст одним сообщением. Для отмены используйте /cancel.',
            InlineKeyboardMarkup([[_button('Очистить заметки', 'v3:work:confirm:' + clear)],
                                  [_button('Отмена', 'v3:work:familycancel')]]))
    if action == 'familywrite' and params:
        from app.family_comments import list_comments
        saved = _get(user, role, params[0])
        if role not in {'teacher', 'tutor'} or 'family_comments' not in sections_for(user, role):
            raise WorkspaceError('section_forbidden')
        list_comments(user, role, saved['student_id'], limit=1)
        chat = update.effective_chat.id
        state = {'user_id': user.id, 'role': role, 'purpose': 'family_comment', 'student_id': saved['student_id']}
        _call(lambda: _client().setex(_key('search', str(chat)), 300, json.dumps(state)))
        return await render_screen(update, 'Введите комментарий для родителей с полным доступом. '
                                   'Перед публикацией потребуется подтверждение.',
                                   InlineKeyboardMarkup([[_button('Отмена', 'v3:work:familycancel')]]))
    if action == 'familycancel':
        if params:
            try:
                _get(user, role, params[0])
            except WorkspaceError:
                pass
            else:
                _call(lambda: _client().delete(_key('screen', params[0])))
        chat = update.effective_chat.id
        _call(lambda: _client().delete(_key('search', str(chat))))
        from app.telegram.v3 import navigation as nav
        state = nav.get_state(chat)
        stack = (state or {}).get('stack') or [HOME]
        origin = stack[-1].split(':')
        if len(origin) >= 3 and origin[:2] == ['v3', 'work'] and nav.read_route(stack[-1]):
            intent = nav.set_intent(nav.Intent(chat, stack, state))
            try:
                try:
                    return await handle(update, user, role, origin[2], origin[3:])
                except WorkspaceError:
                    pass
            finally:
                nav.reset_intent(intent)
        intent = nav.set_intent(nav.Intent(chat, [HOME], state))
        try:
            return await show_home(update, user, role)
        finally:
            nav.reset_intent(intent)
    if action in {'answers', 'resume', 'answer', 'choices', 'select'} and params:
        from app.telegram.v3.screens import work_answers
        saved = _get(user, role, params[0])
        if action == 'resume':
            return await work_answers.return_to_answers(update, user, role, saved)
        if action == 'answers':
            return await work_answers.show_answers(update, user, role, saved['work'], saved.get('page', 1))
        if action == 'choices':
            return await work_answers.show_choices(update, user, role, saved)
        if action == 'select':
            return await work_answers.select_choice(update, user, role, saved)
        return await work_answers.request_input(update, user, role, saved)
    if action == 'find' and params:
        target = {'section': params[0]} if params[0] in sections_for(user, role) else _get(user, role, params[0])
        if target.get('section') not in sections_for(user, role):
            raise WorkspaceError('section_forbidden')
        chat = update.effective_chat.id
        _call(lambda: _client().setex(_key('search', str(chat)), 300, json.dumps(
            {'user_id': user.id, 'role': role, **target})))
        return await render_screen(update, 'Введите поисковый запрос одним сообщением. Для отмены: /cancel.',
                                   InlineKeyboardMarkup([[_button('Главное меню', HOME)]]))
    if action == 'confirm' and params:
        saved = _get(user, role, params[0])
        return await render_screen(update, escape(saved.get('prompt') or 'Подтвердите изменение.'),
            InlineKeyboardMarkup([[_button('Подтвердить', 'v3:work:do:' + params[0])],
                                  [_button('Отмена', 'v3:nav:back')]]))
    if action == 'do' and params:
        saved = _get(user, role, params[0])
        if saved.get('action') not in {'task.update', 'notification.read', 'notification.priority', 'notification.category',
                                      'lesson.cancel', 'lesson.create', 'lesson.reschedule', 'work.create', 'work.deadline.update',
                                      'work.start', 'work.submit', 'digest.preference',
                                      'family_comment.publish', 'family_comment.revoke', 'student.notes.update'}:
            raise WorkspaceError('section_forbidden')
        try:
            result = workspace_command(user, role, saved['action'], saved['data'])
        except WorkspaceError as exc:
            if saved['action'] != 'work.create' or exc.code != 'task_exposure_conflict' or 'assignment_form' not in saved:
                raise
            from app.telegram.v3.screens import assignment_forms
            _call(lambda: _client().delete(_key('screen', params[0])))
            form = {**saved['assignment_form'], 'stage': 'chosen_tasks', 'page': 1}
            return await assignment_forms.show(update, user, role, form,
                notice='Некоторые задания уже выдавались выбранным ученикам. Замените их.')
        _call(lambda: _client().delete(_key('screen', params[0])))
        from app.telegram.v3 import navigation as nav
        chat = update.effective_chat.id
        if saved['action'] in {'work.create', 'work.deadline.update'}:
            intent = nav.set_intent(nav.Intent(chat, [HOME, 'v3:work:list:homework:1'], nav.get_state(chat)))
            try:
                notice = 'Работа назначена.' if saved['action'] == 'work.create' else 'Срок изменён для всех получателей.'
                return await show_list(update, user, role, 'homework', notice=notice)
            finally:
                nav.reset_intent(intent)
        if saved['action'] in {'lesson.create', 'lesson.reschedule'}:
            intent = nav.set_intent(nav.Intent(chat, [HOME, 'v3:work:list:schedule:1:upcoming'], nav.get_state(chat)))
            try:
                notice = 'Урок запланирован.' if saved['action'] == 'lesson.create' else 'Урок перенесён.'
                if 'created_count' in result:
                    notice = f'Серия создана. Уроков: {result["created_count"]}. Пропущено: {len(result.get("skipped", []))}.'
                return await show_list(update, user, role, 'schedule', period='upcoming', notice=notice)
            finally:
                nav.reset_intent(intent)
        if saved['action'] == 'student.notes.update' and saved.get('return_student'):
            origin = saved['return_student']
            state = nav.get_state(chat)
            stack = nav.next_stack((state or {}).get('stack', [HOME]), 'v3:work:item:' + origin)
            intent = nav.set_intent(nav.Intent(chat, stack, state))
            try:
                return await show_item(update, user, role, origin)
            finally:
                nav.reset_intent(intent)
        if saved['action'] == 'work.start' and saved.get('return_work'):
            from app.telegram.v3.screens import work_answers
            work = saved['return_work']
            token = _put(user, role, {'work': work, 'page': 1})
            state = nav.get_state(chat)
            stack = nav.next_stack((state or {}).get('stack', []), 'v3:work:answers:' + token)
            intent = nav.set_intent(nav.Intent(chat, stack, state))
            try:
                return await work_answers.show_answers(update, user, role, work)
            finally:
                nav.reset_intent(intent)
        if saved['action'] == 'notification.category':
            state = nav.get_state(chat)
            route = 'v3:work:category:' + saved['data']['category']
            stack = nav.next_stack((state or {}).get('stack', [HOME, 'v3:work:categories']), route)
            intent = nav.set_intent(nav.Intent(chat, stack, state))
            try:
                return await show_categories(update, user, role, saved['data']['category'])
            finally:
                nav.reset_intent(intent)
        intent = nav.set_intent(nav.Intent(chat, [HOME], nav.get_state(chat)))
        try:
            return await show_home(update, user, role)
        finally:
            nav.reset_intent(intent)
    raise WorkspaceError('screen_expired', 404)


async def handle_search(update, user):
    chat = update.effective_chat.id
    key = _key('search', str(chat))
    raw = _call(lambda: _client().get(key))
    if not raw:
        return False
    saved = json.loads(raw)
    _call(lambda: _client().delete(key))
    role = get_active_context(user)
    if saved.get('user_id') != user.id or saved.get('role') != role:
        return False
    if saved.get('purpose') == 'lesson_form':
        from app.telegram.v3.screens import lesson_forms
        try:
            return await lesson_forms.receive(update, user, role, saved)
        except WorkspaceError:
            await render_screen(update, 'Доступ к уроку или направлению изменился. Откройте актуальное меню.',
                                InlineKeyboardMarkup([[_button('Главное меню', HOME)]]))
            return True
    if saved.get('purpose') == 'assignment_form':
        from app.telegram.v3.screens import assignment_forms
        try:
            return await assignment_forms.receive(update, user, role, saved)
        except WorkspaceError:
            await render_screen(update, 'Доступ к работе изменился. Откройте актуальное меню.',
                                InlineKeyboardMarkup([[_button('Главное меню', HOME)]]))
            return True
    if saved.get('purpose') == 'assignment_deadline':
        from app.telegram.v3.screens import assignment_forms
        try:
            return await assignment_forms.receive_deadline(update, user, role, saved)
        except WorkspaceError:
            await render_screen(update, 'Работа или срок изменились. Откройте актуальную карточку.',
                                InlineKeyboardMarkup([[_button('Главное меню', HOME)]]))
            return True
    if saved.get('purpose') == 'student_notes':
        from app.telegram.student_notes import read_notes
        notes = read_notes(user, role, saved['student_id'])
        if notes['version'] != saved['version']:
            await update.effective_message.reply_text('Заметки изменились. Откройте карточку заново.')
            return True
        body = (update.effective_message.text or '').strip()
        from app.telegram.v3 import navigation as nav
        state = nav.get_state(chat)
        intent = nav.set_intent(nav.Intent(chat, (state or {}).get('stack') or [HOME], state))
        try:
            if not 1 <= len(body) <= 3000:
                _call(lambda: _client().setex(key, 300, json.dumps(saved)))
                await render_screen(update, 'Введите от 1 до 3000 символов.',
                                    InlineKeyboardMarkup([[_button('Отмена', 'v3:work:familycancel')]]))
                return True
            token = _put(user, role, {'action': 'student.notes.update', 'data': {
                'student_id': saved['student_id'], 'version': saved['version'], 'text': body,
                'confirmed': True, 'idempotency_key': secrets.token_urlsafe(24)},
                'prompt': 'Сохранить новые заметки?\n' + body, 'return_student': saved['origin']}, ttl=300)
            await render_screen(update, 'Проверьте заметки перед сохранением.\n' + escape(body),
                InlineKeyboardMarkup([[_button('Сохранить', 'v3:work:do:' + token)],
                                      [_button('Отмена', 'v3:work:familycancel:' + token)]]))
            return True
        finally:
            nav.reset_intent(intent)
    if saved.get('purpose') == 'family_comment':
        body = (update.effective_message.text or '').strip()
        from app.telegram.v3 import navigation as nav
        state = nav.get_state(chat)
        intent = nav.set_intent(nav.Intent(chat, (state or {}).get('stack') or [HOME], state))
        try:
            if not 1 <= len(body) <= 2000:
                _call(lambda: _client().setex(key, 300, json.dumps(saved)))
                await render_screen(update, 'Введите от 1 до 2000 символов.',
                                    InlineKeyboardMarkup([[_button('Отмена', 'v3:work:familycancel')]]))
                return True
            token = _put(user, role, {'action': 'family_comment.publish',
                'data': {'student_id': saved['student_id'], 'body': body, 'confirmed': True,
                         'idempotency_key': secrets.token_urlsafe(24)},
                'prompt': 'Опубликовать для родителей?\n' + body}, ttl=300)
            await render_screen(update, 'Проверьте текст перед публикацией.\n' + escape(body),
                                InlineKeyboardMarkup([[_button('Подтвердить', 'v3:work:do:' + token)],
                                                      [_button('Отмена', 'v3:work:familycancel:' + token)]]))
            return True
        finally:
            nav.reset_intent(intent)
    term = (update.effective_message.text or '').strip()[:80]
    period, sort, status = saved.get('period', 'week'), saved.get('sort'), saved.get('status', 'all')
    token = _put(user, role, {'section': saved['section'], 'page': 1, 'search': term,
                              'period': period, 'child_id': saved.get('child_id'), 'sort': sort, 'status': status})
    from app.telegram.v3 import navigation as nav
    state = nav.get_state(chat)
    intent = nav.set_intent(nav.Intent(chat, nav.next_stack((state or {}).get('stack', []),
                                                           'v3:work:result:' + token), state))
    try:
        await show_list(update, user, role, saved['section'], search=term, period=period,
                        child_id=saved.get('child_id'), sort=sort, status=status)
    finally:
        nav.reset_intent(intent)
    return True
