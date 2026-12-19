"""Presentation of the role home screens using the workspace's authorized read models."""
from __future__ import annotations

from app.models import Student
from app.utils.timezone import format_zoned_datetime, utc_now


_MENU = {
    'teacher': ('schedule', 'review', 'students', 'homework', 'tasks', 'materials', 'finance', 'family_comments'),
    'student': ('schedule', 'homework', 'progress', 'materials', 'tasks', 'finance'),
    'parent': ('children', 'schedule', 'homework', 'progress', 'finance', 'family_comments'),
    'admin': ('problems', 'moderation', 'users', 'activity', 'metrics'),
    'creator': ('metrics', 'problems', 'users', 'moderation', 'activity'),
}
_ACTIONS = {
    'schedule': 'Открыть расписание', 'review': 'Проверить работы', 'students': 'Открыть учеников',
    'homework': 'Открыть домашние задания', 'progress': 'Посмотреть прогресс',
    'children': 'Выбрать ребёнка', 'finance': 'Посмотреть баланс', 'problems': 'Разобрать обращения',
    'moderation': 'Открыть модерацию', 'metrics': 'Посмотреть показатели',
    'tasks': 'Открыть задачи', 'materials': 'Открыть материалы', 'users': 'Открыть пользователей',
    'activity': 'Открыть журнал', 'family_comments': 'Прочитать комментарии',
}
STATUS_LABELS = {
    'planned': 'Запланировано', 'in_progress': 'Идёт', 'completed': 'Проведено',
    'cancelled': 'Отменено', 'canceled_student': 'Отменено учеником', 'missed': 'Пропущено',
    'ASSIGNED': 'Назначено', 'IN_PROGRESS': 'В работе', 'SUBMITTED': 'На проверке',
    'IN_REVIEW': 'На проверке', 'NEEDS_MANUAL_REVIEW': 'Нужна проверка', 'RETURNED': 'На доработке',
    'GRADED': 'Проверено', 'CHECKED': 'Проверено', 'COMPLETED': 'Выполнено',
    'new': 'Новое', 'in_progress': 'В работе', 'resolved': 'Решено',
    'full': 'Полный доступ', 'schedule_only': 'Только расписание', 'financial_only': 'Только баланс',
}


def status_label(value):
    return STATUS_LABELS.get(value, value or '')


def _fmt_pct(value):
    if value is None:
        return None
    try:
        num = float(value)
        return f'{int(num)}%' if num.is_integer() else f'{num:.1f}%'
    except (TypeError, ValueError):
        return f'{value}%'


def _merge_upcoming_lessons(today_items, upcoming_items):
    """Ensure ongoing or later-today planned lessons are never dropped on Home."""
    now = utc_now()
    excluded = {'cancelled', 'canceled_student', 'missed', 'completed'}
    seen = {}
    for item in list(today_items or []) + list(upcoming_items or []):
        lid = item.get('id')
        if lid in seen or item.get('badge') in excluded:
            continue
        raw_start = item.get('starts_at')
        if raw_start:
            try:
                from datetime import timedelta
                from app.utils.timezone import to_utc_instant
                start = to_utc_instant(raw_start)
                duration = int(item.get('duration') or 60)
                if start and item.get('badge') != 'in_progress' and start + timedelta(minutes=duration) < now:
                    continue
            except Exception:
                pass
        seen[lid] = item
    return sorted(seen.values(), key=lambda x: x.get('starts_at') or '')


def build_dashboard(user, role, home, children=(), requested_child=None):
    """Return display blocks, a contextual action and permitted navigation.

    All object reads below go through the same scopes as the corresponding workspace sections.
    """
    from app.telegram import application as reads
    from app.telegram.workspace import WorkspaceError, workspace_read

    sections = set(home['sections'])
    role_key = 'teacher' if role == 'tutor' else role
    ordered = [s for s in _MENU.get(role_key, ()) if s in sections]
    extra = [s for s in ('notifications', 'settings', 'support', 'delivery_history') if s in sections
             and (s != 'delivery_history' or role_key in {'admin', 'creator', 'teacher'})]
    blocks, facts = [], []
    today = home['today']
    zone = home['timezone']

    def block(title, lines, section=None):
        blocks.append({'title': title, 'lines': [str(line) for line in lines if line], 'section': section})

    def fact(label, value, section=None):
        if value is not None:
            facts.append({'label': label, 'value': value, 'section': section})

    def lesson_block(lesson, participant=None):
        if not lesson:
            block('Ближайшее занятие', ['Запланированных занятий пока нет.'], 'schedule' if 'schedule' in sections else None)
            return
        when = format_zoned_datetime(lesson.get('starts_at'), zone, '%d.%m %H:%M')
        lines = [lesson.get('topic'), when + ' · ' + str(lesson.get('duration') or 60) + ' мин',
                 participant or lesson.get('teacher_name'), lesson.get('subject')]
        block('Ближайшее занятие', dict.fromkeys(line for line in lines if line), 'schedule')

    primary = None
    primary_item = None
    primary_label = None
    selected_child = None
    if role_key == 'teacher':
        lessons = today.get('lessons') or []
        if 'schedule' in sections:
            ids = {l['student_id'] for l in lessons if l.get('student_id')}
            names = dict(Student.query.with_entities(Student.student_id, Student.name)
                         .filter(Student.student_id.in_(ids)).all()) if ids else {}
            lesson_block(lessons[0] if lessons else None, names.get(lessons[0].get('student_id')) if lessons else None)
            count = workspace_read(user, role, 'schedule', {'period': 'today', 'count_only': True})['count']
            fact('Занятий сегодня', count, 'schedule')
        review = today.get('pending_review_count', 0)
        if 'review' in sections:
            fact('Работ на проверке', review, 'review')
        if 'homework' in sections:
            fact('Просроченных работ', today.get('overdue_count', 0), 'homework')
            for work in (today.get('urgent_assignments') or [])[:2]:
                block('Просроченная работа', [work.get('title'), work.get('student_name')], 'homework')
        urgent = 0
        if 'tasks' in sections:
            from app.timespace.models import PersonalTask
            from sqlalchemy import or_
            tasks = PersonalTask.query.filter_by(owner_user_id=user.id, deleted_at=None, archived_at=None, status='active')
            urgent_query = tasks.filter(or_(PersonalTask.priority == 'high', PersonalTask.deadline_at < utc_now()))
            urgent = urgent_query.count()
            fact('Срочных личных задач', urgent, 'tasks')
            for task in urgent_query.order_by(PersonalTask.deadline_at.asc().nullslast()).limit(2):
                block('Срочная задача', [task.title, format_zoned_datetime(task.deadline_at, zone)
                      if task.deadline_at else 'Высокий приоритет'], 'tasks')
        primary = 'review' if review and 'review' in sections else 'tasks' if urgent and 'tasks' in sections else 'schedule'
    elif role_key == 'student':
        lessons = today.get('lessons') or []
        if 'schedule' in sections:
            lesson_block(lessons[0] if lessons else None)
        active = []
        if 'homework' in sections:
            count = workspace_read(user, role, 'homework', {'status': 'active', 'count_only': True})['count']
            active = workspace_read(user, role, 'homework', {'status': 'active', 'page_size': 1})['items'] if count else []
            fact('Заданий в работе', count, 'homework')
            fact('Просрочено', today.get('overdue_count', 0), 'homework')
            if active:
                work = active[0]
                deadline = format_zoned_datetime(work['deadline'], zone) if work.get('deadline') else None
                block('Следующее задание', [work.get('title'), work.get('subtitle'),
                      'Срок ' + deadline if deadline else 'Без срока', status_label(work.get('badge'))], 'homework')
                primary_item = {k: work[k] for k in ('id', 'title', 'submission_id', 'student_id')}
                primary_label = {'ASSIGNED': 'Начать задание', 'IN_PROGRESS': 'Продолжить задание',
                                 'RETURNED': 'Доработать задание'}.get(work.get('badge'))
        if 'progress' in sections:
            from app.telegram.learning_insights import progress_summary
            summary = progress_summary(reads._student_ids_for_context(user, 'student'), include_achievements=True)
            recent = summary['weeks'][-1]
            pct_text = _fmt_pct(recent['average'])
            fact('Средний результат за 7 дней', pct_text if pct_text is not None else 'Нет результатов', 'progress')
            for entry in summary.get('experience', [])[:1]:
                fact('Уровень', f"Уровень {entry['level']}", 'progress')
                fact('Опыт', f"{entry['xp']} XP", 'progress')
        primary = 'homework' if active else 'schedule' if lessons else 'progress'
    elif role_key == 'parent':
        allowed = {c.student_id: c for c in children}
        if requested_child is not None:
            from app.telegram.assignment_access import positive_id
            selected_child = positive_id(requested_child)
            if selected_child not in allowed:
                raise WorkspaceError('child_not_found', 404)
        else:
            preferred = getattr(getattr(user, 'profile', None), 'telegram_selected_child_id', None)
            selected_child = preferred if preferred in allowed else next(iter(allowed), None)
        if selected_child:
            child = allowed[selected_child]
            block('Выбранный ребёнок', [child.name], 'children')
            if child.access_level in {'full', 'schedule_only'} and 'schedule' in sections:
                lesson_block(child.next_lesson)
                attendance = workspace_read(user, role, 'schedule',
                    {'period': 'history', 'child_id': selected_child, 'page_size': 1}).get('attendance')
                if attendance:
                    fact('Посещаемость за 30 дней', f"{attendance['completed']} проведено · {attendance['missed']} пропущено", 'schedule')
            if child.access_level == 'full':
                if 'progress' in sections:
                    fact('Последний результат', f'{child.latest_result_percent:g}%' if child.latest_result_percent is not None else 'Нет опубликованных результатов', 'progress')
                if 'homework' in sections:
                    fact('Активных заданий', child.active_assignments, 'homework')
                    fact('Просрочено', child.overdue_assignments, 'homework')
                if 'family_comments' in sections:
                    comments = workspace_read(user, role, 'family_comments', {'child_id': selected_child, 'page_size': 2})['items']
                    if comments:
                        block('Комментарии преподавателей', [c['subtitle'][:180] for c in comments], 'family_comments')
            if child.access_level in {'full', 'financial_only'} and 'finance' in sections:
                finance = workspace_read(user, role, 'entity_detail', {'kind': 'finance', 'id': selected_child})
                balance = finance.get('balance')
                fact('Баланс занятий', f'{balance} занятий' if balance is not None else 'Нет данных', 'finance')
            primary = 'schedule' if child.access_level != 'financial_only' else 'finance'
        else:
            block('Семья', ['Подтверждённых связей с детьми пока нет.'], 'children')
            primary = 'children'
    elif role_key in {'admin', 'creator'}:
        metrics = home.get('metrics')
        if role_key == 'creator' and metrics:
            current, previous = metrics['current'], metrics['previous']
            delta = current['completed_lessons'] - previous['completed_lessons']
            block('Динамика занятий за 30 дней', [f"{current['completed_lessons']} проведено",
                  f'Изменение к предыдущим 30 дням · {delta:+d}'], 'metrics')
        if 'problems' in sections:
            from app.telegram.operations import support_list
            support = support_list(user, role, {'overview': True})
            fact('Открытых обращений', support['count'], 'problems')
            for item in support['items']:
                if role_key == 'creator' and item['priority'] not in {'critical', 'high'}:
                    continue
                block(item['title'], [item['summary'], {'critical': 'Критический приоритет', 'high': 'Высокий приоритет',
                      'normal': 'Обычный приоритет', 'low': 'Низкий приоритет'}.get(item['priority']),
                      status_label(item['status'])], 'problems')
            primary = 'problems' if support['count'] and (role_key == 'admin' or
                any(i['priority'] in {'critical', 'high'} for i in support['items'])) else None
        if 'moderation' in sections:
            from app.telegram.operations import moderation_list
            count = moderation_list(user, role, {'overview': True})['count']
            fact('Задач на модерации', count, 'moderation')
            if not primary and count:
                primary = 'moderation'
        if metrics:
            fact('Активных преподавателей', metrics.get('active_teachers'), 'users')
            fact('Активных учеников', metrics.get('active_students'), 'users')
            current, previous = metrics['current'], metrics['previous']
            fact('Проведено за 30 дней', current.get('completed_lessons'), 'metrics')
            if current.get('completed_lessons') is not None and previous.get('completed_lessons') is not None:
                delta = current['completed_lessons'] - previous['completed_lessons']
                fact('Изменение числа занятий', f'{delta:+d}', 'metrics')
        if 'activity' in sections:
            events = workspace_read(user, role, 'activity', {'page_size': 2}).get('items', [])
            if events:
                block('Последние события', [' · '.join(filter(None, (e.get('title'), e.get('subtitle')))) for e in events], 'activity')
        primary = primary or ('metrics' if role_key == 'creator' else None)

    if primary not in sections:
        primary = next(iter(ordered), None)
    if primary and primary not in ordered and primary not in extra:
        ordered.insert(0, primary)
    if primary in ordered:
        ordered.remove(primary)
        ordered.insert(0, primary)
    menu = ordered[:5]
    more = [s for s in ordered[5:] + extra if s not in menu]
    action = {'section': primary, 'label': primary_label or _ACTIONS.get(primary, '')} if primary else None
    if action and primary_item and primary == 'homework':
        action['item'] = primary_item
    # Keep structured, permission-scoped data for the richer Mini App presentation.
    premium = {}
    if 'schedule' in sections and role_key in {'student', 'teacher', 'parent'}:
        child_access = allowed.get(selected_child) if role_key == 'parent' else None
        if role_key != 'parent' or child_access and child_access.access_level in {'full', 'schedule_only'}:
            scope = {'child_id': selected_child} if role_key == 'parent' else {}
            upcoming_raw = workspace_read(user, role, 'schedule',
                {**scope, 'period': 'upcoming', 'page_size': 6})['items']
            today_raw = workspace_read(user, role, 'schedule',
                {**scope, 'period': 'today', 'page_size': 10})['items']
            premium['lessons'] = _merge_upcoming_lessons(today_raw, upcoming_raw)[:6]
            if role_key in {'teacher', 'student'}:
                premium['today_lessons'] = today_raw
    if role_key == 'student' and 'schedule' in sections and premium.get('lessons'):
        lessons = premium['lessons']
        for b in blocks:
            if b.get('title') == 'Ближайшее занятие' and b.get('lines') == ['Запланированных занятий пока нет.']:
                first = lessons[0]
                when = format_zoned_datetime(first.get('starts_at'), zone, '%d.%m %H:%M')
                b['lines'] = list(dict.fromkeys(str(line) for line in (
                    first.get('title') or first.get('topic'),
                    when + ' · ' + str(first.get('duration') or 60) + ' мин',
                    first.get('teacher_name') or first.get('participant'),
                    first.get('subject'),
                ) if line))
                break
    if 'homework' in sections and role_key in {'student', 'parent'}:
        if role_key == 'student' or selected_child and allowed[selected_child].access_level == 'full':
            scope = {'child_id': selected_child} if role_key == 'parent' else {}
            premium['work'] = workspace_read(user, role, 'homework',
                {**scope, 'status': 'active', 'page_size': 4})['items']
    if role_key == 'teacher' and 'review' in sections:
        premium['review'] = workspace_read(user, role, 'review', {'page_size': 4})['items']
    if role_key == 'student' and 'progress' in sections:
        premium['progress'] = summary
    if role_key == 'student' and 'finance' in sections:
        try:
            s_ids = list(reads._student_ids_for_context(user, 'student'))
            if s_ids:
                bal = Student.query.with_entities(Student.lessons_balance).filter(Student.student_id.in_(s_ids)).scalar()
                if bal is not None:
                    premium['balance'] = int(bal)
        except Exception:
            pass
    if role_key == 'parent' and selected_child:
        child = allowed[selected_child]
        premium['child'] = {'name': child.name, 'access': child.access_level,
                            'latest_result': child.latest_result_percent}
    if role_key in {'admin', 'creator'} and metrics:
        premium['metrics'] = metrics
    if role_key in {'admin', 'creator'} and 'problems' in sections:
        premium['support'] = support['items']
    return {'primary': action, 'blocks': blocks, 'facts': facts, 'menu': menu,
            'more': more, 'child_id': selected_child, 'premium': premium}
