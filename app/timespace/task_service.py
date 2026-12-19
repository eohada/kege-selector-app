"""Shared personal task commands. The caller owns the transaction."""
from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.models import PersonalCalendar, PersonalTask, User, db
from app.timespace.flags import reminders_enabled
from app.utils.timezone import is_valid_timezone, parse_iso_instant, parse_local_to_utc, utc_now


class TaskError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _deadline(value, zone, fold=None):
    if not value:
        return None
    try:
        return parse_iso_instant(value)
    except ValueError:
        try:
            wall = datetime.fromisoformat(str(value))
            return parse_local_to_utc(wall.date().isoformat(), wall.time().isoformat(timespec='minutes'),
                                      zone, fold=fold, ambiguous_policy='reject')
        except (ValueError, TypeError) as exc:
            raise TaskError('Некорректное время задачи.') from exc


def _checklist(items):
    if not isinstance(items, list) or len(items) > 100:
        raise TaskError('Список должен содержать не более 100 пунктов.')
    result = []
    for item in items:
        label = item if isinstance(item, str) else item.get('text') if isinstance(item, dict) else None
        if not isinstance(label, str) or not 1 <= len(label.strip()) <= 300:
            raise TaskError('Некорректный пункт списка.')
        result.append({'text': label.strip(), 'done': bool(isinstance(item, dict) and item.get('done'))})
    return result


def _changed(owner_id, task_id):
    if reminders_enabled():
        from app.timespace.reminder_engine import enqueue_outbox
        enqueue_outbox(event_type='source_changed', target_type='personal_task',
                       target_id=task_id, owner_user_id=owner_id)


def create_personal_task(owner_id, data, default_zone):
    key = str(data.get('idempotency_key') or '').strip()
    if len(key) > 80:
        raise TaskError('Слишком длинный ключ запроса.')
    if key:
        existing = PersonalTask.query.filter_by(owner_user_id=owner_id, idempotency_key=key).first()
        if existing:
            return existing, True
    title = str(data.get('title') or '').strip()
    if not 1 <= len(title) <= 200:
        raise TaskError('Укажите название до 200 символов.')
    zone = data.get('timezone') or default_zone
    if not isinstance(zone, str) or not is_valid_timezone(zone):
        raise TaskError('Некорректный часовой пояс.')
    zone = ZoneInfo(zone).key
    priority = data.get('priority') or 'normal'
    if priority not in {'low', 'normal', 'high'}:
        raise TaskError('Некорректный приоритет.')
    try:
        planned = date.fromisoformat(data['planned_on']) if data.get('planned_on') else None
        calendar_id = int(data['calendar_id']) if data.get('calendar_id') else None
    except (ValueError, TypeError):
        raise TaskError('Некорректная дата или календарь.')
    checklist = _checklist(data.get('checklist', []))
    deadline = _deadline(data.get('deadline_local'), zone, data.get('deadline_fold'))
    # Serialize default-calendar creation and idempotent writes per owner.
    if not User.query.filter_by(id=owner_id, is_active=True).with_for_update().first():
        raise TaskError('Аккаунт недоступен.', 403)
    if key:
        existing = PersonalTask.query.filter_by(owner_user_id=owner_id, idempotency_key=key).first()
        if existing:
            return existing, True
    if calendar_id:
        calendar = PersonalCalendar.query.filter_by(id=calendar_id, owner_user_id=owner_id,
                                                   deleted_at=None, archived_at=None).first()
        if not calendar:
            raise TaskError('Календарь не найден.', 404)
    else:
        calendar = PersonalCalendar.query.filter_by(owner_user_id=owner_id, is_default=True,
                                                   deleted_at=None, archived_at=None).first()
        if not calendar:
            old = PersonalCalendar.query.filter_by(owner_user_id=owner_id, is_default=True, deleted_at=None).first()
            if old:
                old.is_default = False
                db.session.flush()
            calendar = PersonalCalendar(owner_user_id=owner_id, name='Личное', color_token='blue', is_default=True)
            db.session.add(calendar)
            db.session.flush()
    task = PersonalTask(owner_user_id=owner_id, calendar_id=calendar.id, title=title,
                        description=str(data.get('description') or '')[:10000] or None, checklist=checklist,
                        priority=priority, planned_on=planned, deadline_at=deadline,
                        timezone_name=zone, idempotency_key=key or None)
    db.session.add(task)
    db.session.flush()
    _changed(owner_id, task.id)
    return task, False


def update_personal_task(owner_id, task_id, data):
    task = PersonalTask.query.filter_by(id=task_id, owner_user_id=owner_id, deleted_at=None).with_for_update().first()
    if not task:
        raise TaskError('Задача не найдена.', 404)
    try:
        revision = int(data.get('revision'))
    except (ValueError, TypeError):
        raise TaskError('Обновите данные задачи.', 409)
    if revision != task.revision:
        raise TaskError('Задача уже изменилась. Обновите данные.', 409)
    changes = {}
    if 'title' in data:
        title = str(data['title']).strip()
        if not 1 <= len(title) <= 200:
            raise TaskError('Некорректное название.')
        changes['title'] = title
    if 'description' in data:
        changes['description'] = str(data['description'] or '')[:10000] or None
    if 'checklist' in data:
        changes['checklist'] = _checklist(data['checklist'])
    if 'planned_on' in data:
        try:
            changes['planned_on'] = date.fromisoformat(data['planned_on']) if data['planned_on'] else None
        except (ValueError, TypeError):
            raise TaskError('Некорректная дата.')
    if 'priority' in data:
        if data['priority'] not in {'low', 'normal', 'high'}:
            raise TaskError('Некорректный приоритет.')
        changes['priority'] = data['priority']
    if 'status' in data:
        if data['status'] not in {'active', 'completed', 'archived'}:
            raise TaskError('Некорректный статус.')
        changes['status'] = data['status']
        changes['completed_at'] = utc_now() if data['status'] == 'completed' else None
        changes['archived_at'] = utc_now() if data['status'] == 'archived' else None
    if 'deadline_local' in data:
        changes['deadline_at'] = _deadline(data['deadline_local'], task.timezone_name, data.get('deadline_fold'))
    for field, value in changes.items():
        setattr(task, field, value)
    task.revision += 1
    task.updated_at = utc_now()
    _changed(owner_id, task.id)
    return task
