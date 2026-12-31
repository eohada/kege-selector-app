"""Exercise Telegram object access with deliberately different user and student IDs."""
import hashlib
import hmac
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import pytest

pytestmark = pytest.mark.live_infra
import redis

from app.models import Assignment, FamilyTie, Student, Submission, User, UserProfile, db
from app.telegram.family_access import parent_students

TOKEN = 'synthetic-telegram-token'


def test_workspace_sorting_preserves_scope_filters_and_stable_order(app, family):
    from app.models import Lesson
    from app.telegram.workspace import WorkspaceError, workspace_read

    with app.app_context():
        student = db.session.get(User, 102)
        teacher = db.session.get(User, 104)
        db.session.get(Student, 202).mentor_id = teacher.id
        now = datetime.now(timezone.utc)
        early = Assignment(title='Zeta', assignment_type='homework', created_by_id=104, deadline=now + timedelta(hours=1))
        late = Assignment(title='Alpha', assignment_type='homework', created_by_id=104, deadline=now + timedelta(days=2))
        db.session.add_all([early, late])
        db.session.flush()
        db.session.add_all([Submission(assignment_id=early.assignment_id, student_id=202, status='ASSIGNED'),
                            Submission(assignment_id=late.assignment_id, student_id=202, status='SUBMITTED'),
                            Lesson(student_id=202, teacher_id=104, topic='Zeta', lesson_date=now + timedelta(hours=1)),
                            Lesson(student_id=202, teacher_id=104, topic='Alpha', lesson_date=now + timedelta(hours=2))])
        db.session.commit()
        default = workspace_read(student, 'student', 'homework', {})
        assert [x['title'] for x in default['items']] == ['Zeta', 'First', 'Alpha']
        assert default['sort'] == 'date' and len(default['sort_options']) == 3
        by_title = workspace_read(student, 'student', 'homework', {'sort': 'title'})
        assert [x['title'] for x in by_title['items']] == ['Alpha', 'First', 'Zeta']
        filtered = workspace_read(student, 'student', 'homework', {'sort': 'title', 'status': 'SUBMITTED', 'search': 'Al'})
        assert [x['title'] for x in filtered['items']] == ['Alpha']
        Submission.query.filter_by(assignment_id=late.assignment_id, student_id=202).one().status = 'IN_REVIEW'
        Submission.query.filter_by(assignment_id=early.assignment_id, student_id=202).one().status = 'CHECKED'
        db.session.commit()
        assert [x['title'] for x in workspace_read(student, 'student', 'homework',
                {'status': 'review_pending'})['items']] == ['Alpha']
        assert {x['title'] for x in workspace_read(student, 'student', 'homework',
                {'status': 'finished'})['items']} == {'First', 'Zeta'}
        assert [x['title'] for x in workspace_read(teacher, 'teacher', 'schedule',
                {'period': 'upcoming', 'sort': 'title'})['items']] == ['Alpha', 'Zeta']
        with pytest.raises(WorkspaceError, match='invalid_sort'):
            workspace_read(student, 'student', 'homework', {'sort': 'arbitrary_sql'})


def test_bot_sort_and_search_restore_list_context(app, family, session_redis, monkeypatch):
    import asyncio
    from app.telegram.v3.screens import workspace as bot

    render = AsyncMock()
    monkeypatch.setattr(bot, 'render_screen', render)
    monkeypatch.setattr(bot, 'get_active_context', lambda *args: 'student')
    monkeypatch.setattr(bot, 'get_mini_app_url', lambda: '')
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=10102), effective_message=SimpleNamespace(text='First'))
    with app.app_context():
        user = db.session.get(User, 102)
        asyncio.run(bot.show_list(update, user, 'student', 'homework', search='First', status='GRADED', sort='title'))
        buttons = [b for row in render.await_args.args[2].inline_keyboard for b in row]
        filters = next(b for b in buttons if b.text == 'Фильтры и поиск').callback_data.rsplit(':', 1)[1]
        asyncio.run(bot.show_filters(update, user, 'student', filters))
        buttons = [b for row in render.await_args.args[2].inline_keyboard for b in row]
        date = next(b for b in buttons if b.text == 'По сроку').callback_data.rsplit(':', 1)[1]
        state = bot._get(user, 'student', date)
        assert (state['search'], state['status'], state['sort']) == ('First', 'GRADED', 'date')
        find = next(b for b in buttons if b.text == 'Поиск').callback_data.rsplit(':', 1)[1]
        asyncio.run(bot.handle(update, user, 'student', 'find', [find]))
        assert asyncio.run(bot.handle_search(update, user))
        buttons = [b for row in render.await_args.args[2].inline_keyboard for b in row]
        filters = next(b for b in buttons if b.text == 'Фильтры и поиск').callback_data.rsplit(':', 1)[1]
        asyncio.run(bot.show_filters(update, user, 'student', filters))
        buttons = [b for row in render.await_args.args[2].inline_keyboard for b in row]
        selected = next(b for b in buttons if b.text == '✓ По названию')
        state = bot._get(user, 'student', selected.callback_data.rsplit(':', 1)[1])
        assert (state['search'], state['status'], state['sort']) == ('First', 'GRADED', 'title')


def test_bot_student_progress_shows_recorded_experience_and_achievements(app, family, session_redis, monkeypatch):
    import asyncio
    from app.models import UserAchievement
    from app.telegram.v3.screens import workspace as bot

    render = AsyncMock()
    monkeypatch.setattr(bot, 'render_screen', render)
    monkeypatch.setattr(bot, 'get_mini_app_url', lambda: '')
    with app.app_context():
        student = db.session.get(Student, 202)
        student.xp, student.level = 125, 2
        db.session.add(UserAchievement(student_id=student.student_id, achievement_key='first_step'))
        db.session.commit()
        asyncio.run(bot.show_list(None, db.session.get(User, 102), 'student', 'progress'))
        text = render.await_args.args[1]
        assert '125 XP' in text and 'Уровень 2' in text and 'Первый шаг' in text
        asyncio.run(bot.show_list(None, db.session.get(User, 101), 'parent', 'progress'))
        assert '125 XP' not in render.await_args.args[1] and 'Первый шаг' not in render.await_args.args[1]


def test_bot_assigns_selected_template_after_confirmation(app, family, session_redis, monkeypatch):
    import asyncio
    from app.models import Tasks, TaskTemplate
    from core.db_models import TemplateTask
    from app.telegram.v3.screens import assignment_forms, workspace as bot
    from app.telegram.workspace import WorkspaceError

    render = AsyncMock()
    monkeypatch.setattr(bot, 'render_screen', render)
    monkeypatch.setattr(assignment_forms, 'render_screen', render)
    monkeypatch.setattr(bot, 'get_active_context', lambda *args: 'teacher')
    monkeypatch.setattr(bot, 'get_mini_app_url', lambda: '')
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=10104), effective_message=SimpleNamespace(text=''))
    def button(label):
        return next(b.callback_data for row in render.await_args.args[2].inline_keyboard
                    for b in row if b.text == label or b.text.startswith(label + ' · '))
    def click(label):
        route = button(label).split(':')
        asyncio.run(bot.handle(update, teacher, 'teacher', route[2], route[3:]))
    with app.app_context():
        teacher, other = (db.session.get(User, uid) for uid in (104, 105))
        db.session.get(Student, 202).mentor_id = 104
        task = Tasks(task_number=1, content_html='Public exercise', ingest_status='ready', is_active=True)
        template = TaskTemplate(name='QA template', template_type='homework', created_by=104, is_active=True)
        db.session.add_all([task, template])
        db.session.flush()
        db.session.add(TemplateTask(template_id=template.template_id, task_id=task.task_id))
        db.session.commit()
        with pytest.raises(WorkspaceError):
            asyncio.run(assignment_forms.show(update, other, 'student'))
        asyncio.run(bot.show_list(update, teacher, 'teacher', 'homework'))
        click('Создать работу')
        click('Child A')
        click('К заданиям')
        click('Текст')
        assert 'Public exercise' in render.await_args.args[1]
        click('Назад')
        click('Найти')
        update.effective_message.text = 'Public'
        assert asyncio.run(bot.handle_search(update, teacher))
        click('Из шаблона')
        click('QA template')
        click('Выбранные задания')
        click('Задача №1 · 1 б. ×')
        click('Назад к выбору')
        click('Задача №1')
        click('Баллы')
        update.effective_message.text = '1=4'
        assert asyncio.run(bot.handle_search(update, teacher))
        click('Данные работы')
        click('Закрыть сдачу после срока')
        click('Ввести данные работы')
        day = (datetime.now(timezone.utc) + timedelta(days=2)).date()
        update.effective_message.text = 'QA bot work\n' + day.isoformat() + ' 12:00\nОписание'
        assert asyncio.run(bot.handle_search(update, teacher))
        assert Assignment.query.filter_by(title='QA bot work').count() == 0
        confirm = button('Подтвердить').split(':')
        asyncio.run(bot.handle(update, teacher, 'teacher', confirm[2], confirm[3:]))
        work = Assignment.query.filter_by(title='QA bot work').one()
        assert work.description == 'Описание' and work.hard_deadline
        assert len(work.tasks) == 1 and work.tasks[0].max_score == 4
        assert Submission.query.filter_by(assignment_id=work.assignment_id, student_id=202).count() == 1
        previous_deadline = work.deadline
        asyncio.run(bot.show_list(update, teacher, 'teacher', 'homework'))
        click('QA bot work')
        click('Изменить срок')
        update.effective_message.text = (day + timedelta(days=1)).isoformat() + ' 12:00'
        assert asyncio.run(bot.handle_search(update, teacher))
        db.session.refresh(work)
        assert work.deadline == previous_deadline
        click('Подтвердить')
        db.session.refresh(work)
        assert work.deadline != previous_deadline
        with pytest.raises(WorkspaceError):
            asyncio.run(bot.handle(update, teacher, 'teacher', confirm[2], confirm[3:]))
        asyncio.run(bot.show_list(update, teacher, 'teacher', 'homework'))
        click('Создать работу')
        click('Child A')
        click('К заданиям')
        click('Из шаблона')
        click('QA template')
        click('Данные работы')
        click('Ввести данные работы')
        update.effective_message.text = 'QA повтор\n' + day.isoformat() + ' 12:00'
        assert asyncio.run(bot.handle_search(update, teacher))
        click('Подтвердить')
        assert 'уже выдавались' in render.await_args.args[1]
        assert Assignment.query.filter_by(title='QA повтор').count() == 0


def test_assignment_deadline_change_checks_owner_version_and_replay(app, family, session_redis, monkeypatch):
    from app.telegram.workspace import WorkspaceError, workspace_command
    from app.telegram.reminders import reminder_allowed
    from app.utils.timezone import format_utc_iso_z

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setattr('app.telegram.reminders.is_notification_enabled_for_user', lambda *args: True)
    with app.app_context():
        teacher, other = (db.session.get(User, uid) for uid in (104, 105))
        assignment = db.session.get(Assignment, family['assignment'])
        sub = db.session.get(Submission, family['submission'])
        sub.status = 'ASSIGNED'
        db.session.commit()
        expected = format_utc_iso_z(assignment.deadline)
        meta = {'recipient_role': 'student', 'submission_id': sub.submission_id,
                'assignment_id': assignment.assignment_id, 'student_id': sub.student_id, 'deadline_at': expected}
        assert reminder_allowed(102, 'assignment_deadline_24h', meta)
        day = (datetime.now(timezone.utc) + timedelta(days=4)).date().isoformat()
        data = {'id': assignment.assignment_id, 'expected_deadline': expected, 'date': day, 'time': '12:00',
                'confirmed': True, 'idempotency_key': 'qa-deadline-update-123456'}
        with pytest.raises(WorkspaceError):
            workspace_command(other, 'teacher', 'work.deadline.update', data)
        with pytest.raises(WorkspaceError):
            workspace_command(teacher, 'teacher', 'work.deadline.update', {**data, 'confirmed': False})
        db.session.rollback()
        result = workspace_command(teacher, 'teacher', 'work.deadline.update', data)
        assert result['deadline'] != expected
        assert not reminder_allowed(102, 'assignment_deadline_24h', meta)
        assert reminder_allowed(102, 'assignment_deadline_24h', {**meta, 'deadline_at': result['deadline']})
        assert workspace_command(teacher, 'teacher', 'work.deadline.update', data)['replay']
        with pytest.raises(WorkspaceError) as stale:
            workspace_command(teacher, 'teacher', 'work.deadline.update',
                              {**data, 'idempotency_key': 'qa-deadline-stale-123456'})
        assert stale.value.code == 'conflict'
        db.session.rollback()


def test_bot_creates_and_reschedules_lessons_only_after_confirmation(app, family, session_redis, monkeypatch):
    import asyncio
    from zoneinfo import ZoneInfo
    from app.models import Lesson
    from core.db_models import TeacherWeeklyAvailability
    from app.telegram.v3 import navigation as nav
    from app.telegram.v3.screens import lesson_forms, workspace as bot
    from app.telegram.workspace import WorkspaceError

    render = AsyncMock()
    monkeypatch.setattr(bot, 'render_screen', render)
    monkeypatch.setattr(lesson_forms, 'render_screen', render)
    monkeypatch.setattr(bot, 'get_active_context', lambda *args: 'teacher')
    monkeypatch.setattr(bot, 'get_mini_app_url', lambda: '')
    update = SimpleNamespace(effective_chat=SimpleNamespace(id=10104), effective_message=SimpleNamespace(text=''))
    def button(prefix):
        return next(b.callback_data.rsplit(':', 1)[1] for row in render.await_args.args[2].inline_keyboard
                    for b in row if b.callback_data and b.callback_data.startswith(prefix))
    def invoke(action, token):
        asyncio.run(bot.handle(update, teacher, 'teacher', action, [token]))
    with app.app_context():
        teacher, other = (db.session.get(User, uid) for uid in (104, 105))
        db.session.get(Student, 202).mentor_id = 104
        for day in range(7):
            db.session.add(TeacherWeeklyAvailability(teacher_id=104, weekday=day, start_time='08:00', end_time='22:00'))
        db.session.commit()
        asyncio.run(bot.show_list(update, teacher, 'teacher', 'students'))
        item = button('v3:work:item:')
        invoke('item', item)
        create = button('v3:work:lessonnew:')
        with pytest.raises(WorkspaceError):
            lesson_forms._check(other, 'teacher', {'kind': 'create', 'student_id': 202})
        with monkeypatch.context() as patch:
            patch.setattr(nav, 'get_state', lambda chat: {
                'message_id': 1, 'stack': [nav.HOME, 'v3:work:list:students:1', 'v3:work:item:' + item]})
            invoke('lessonnew', create)
            markup = nav._toolbar(render.await_args.args[2], nav.get_state(10104)['stack'])
            back = next(b for row in markup.inline_keyboard for b in row if b.text == 'Назад')
            assert back.callback_data == 'v3:work:familycancel'
            asyncio.run(bot.handle(update, teacher, 'teacher', 'familycancel', []))
            assert 'Child A' in render.await_args.args[1]
            assert not asyncio.run(bot.handle_search(update, teacher))
            asyncio.run(bot.handle(update, teacher, 'teacher', 'familycancel', ['expired']))
            assert 'Child A' in render.await_args.args[1]
            patch.setattr(nav, 'get_state', lambda chat: {
                'message_id': 1, 'stack': [nav.HOME, 'v3:work:item:expired']})
            asyncio.run(bot.handle(update, teacher, 'teacher', 'familycancel', []))
            assert 'Кабинет' in render.await_args.args[1]
        invoke('lessonnew', create)
        day = (datetime.now(ZoneInfo('Europe/Moscow')) + timedelta(days=3)).date()
        update.effective_message.text = 'invalid'
        assert asyncio.run(bot.handle_search(update, teacher))
        update.effective_message.text = f'{day.isoformat()} 12:00\n60\nQA lesson'
        assert asyncio.run(bot.handle_search(update, teacher))
        confirm = button('v3:work:do:')
        assert Lesson.query.filter_by(topic='QA lesson').count() == 0
        invoke('do', confirm)
        lesson = Lesson.query.filter_by(topic='QA lesson').one()
        original = lesson.lesson_date
        asyncio.run(bot.show_list(update, teacher, 'teacher', 'schedule', period='upcoming'))
        invoke('item', button('v3:work:item:'))
        invoke('lessonmove', button('v3:work:lessonmove:'))
        update.effective_message.text = f'{day.isoformat()} 14:00'
        assert asyncio.run(bot.handle_search(update, teacher))
        confirm = button('v3:work:do:')
        db.session.refresh(lesson)
        assert lesson.lesson_date == original
        invoke('do', confirm)
        db.session.refresh(lesson)
        assert lesson.lesson_date != original and Lesson.query.filter_by(topic='QA lesson').count() == 1
        asyncio.run(bot.show_list(update, teacher, 'teacher', 'students'))
        invoke('item', button('v3:work:item:'))
        invoke('lessonnew', button('v3:work:lessonnew:'))
        start = day + timedelta(days=8)
        update.effective_message.text = f'{start} 12:00\n60\nQA series\nеженедельно до {start + timedelta(days=7)}'
        assert asyncio.run(bot.handle_search(update, teacher))
        confirm = button('v3:work:do:')
        assert Lesson.query.filter_by(topic='QA series').count() == 0
        invoke('do', confirm)
        assert Lesson.query.filter_by(topic='QA series').count() == 2
        assert 'Уроков: 2' in render.await_args.args[1]
        with pytest.raises(WorkspaceError):
            invoke('do', confirm)


def test_student_notes_share_platform_storage_and_recheck_mentor(app, family, monkeypatch):
    from app.telegram.student_notes import read_notes
    from app.telegram.workspace import WorkspaceError, workspace_command, workspace_read

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('ENVIRONMENT', 'local')
    with app.app_context():
        student = db.session.get(Student, 202)
        student.mentor_id = 104
        student.notes = 'Platform note'
        db.session.commit()
        teacher, other = (db.session.get(User, uid) for uid in (104, 105))
        notes = read_notes(teacher, 'teacher', 202)
        assert notes['text'] == 'Platform note' and notes['can_edit']
        detail = workspace_read(teacher, 'teacher', 'entity_detail', {'kind': 'students', 'id': 202})
        assert detail['private_notes'] == 'Platform note' and detail['notes_version'] == notes['version']
        payload = {'student_id': 202, 'text': 'Updated note', 'version': notes['version'],
                   'confirmed': True, 'idempotency_key': 'student-notes-request-0001'}
        result = workspace_command(teacher, 'teacher', 'student.notes.update', payload)
        assert not result['replay'] and student.notes == 'Updated note'
        assert workspace_command(teacher, 'teacher', 'student.notes.update', payload)['replay']
        with pytest.raises(WorkspaceError, match='notes_changed'):
            workspace_command(teacher, 'teacher', 'student.notes.update',
                              {**payload, 'idempotency_key': 'student-notes-request-0002'})
        db.session.rollback()
        for user, role in [(other, 'teacher'), (db.session.get(User, 101), 'parent'),
                           (db.session.get(User, 102), 'student')]:
            with pytest.raises(WorkspaceError):
                workspace_command(user, role, 'student.notes.update', payload)
        student.notes = 'Updated on web'
        db.session.commit()
        assert read_notes(teacher, 'teacher', 202)['text'] == 'Updated on web'
        student.notes = 'x' * 20001
        db.session.commit()
        detail = workspace_read(teacher, 'teacher', 'entity_detail', {'kind': 'students', 'id': 202})
        assert not detail['can_edit_notes'] and detail['notes_profile_url'].endswith('/students/202')
        assert len(detail['private_notes']) == 4000
        with pytest.raises(WorkspaceError, match='notes_too_long'):
            workspace_command(teacher, 'teacher', 'student.notes.update',
                              {**payload, 'idempotency_key': 'student-notes-request-0003'})
        db.session.rollback()
        student.mentor_id = 105
        db.session.commit()
        with pytest.raises(WorkspaceError):
            workspace_command(teacher, 'teacher', 'student.notes.update', payload)
        monkeypatch.setenv('ENVIRONMENT', 'sandbox')
        with pytest.raises(WorkspaceError):
            read_notes(other, 'teacher', 202)


def test_v3_student_notes_edit_and_confirm(app, family, session_redis, monkeypatch):
    import asyncio
    from app.telegram.v3.screens import workspace as screen
    from app.telegram.sessions import _key
    from app.telegram.student_notes import read_notes

    monkeypatch.setenv('ENVIRONMENT', 'local')
    render = AsyncMock()
    monkeypatch.setattr(screen, 'render_screen', render)
    monkeypatch.setattr(screen, 'get_active_context', lambda user, *args: 'teacher')
    with app.app_context():
        student, teacher = db.session.get(Student, 202), db.session.get(User, 104)
        student.mentor_id, student.notes = 104, 'Original'
        db.session.commit()
        update = SimpleNamespace(effective_chat=SimpleNamespace(id=10104),
                                 effective_message=SimpleNamespace(text='Edited in bot', reply_text=AsyncMock()))
        origin = screen._put(teacher, 'teacher', {'section': 'students', 'item_id': 202})
        action = screen._put(teacher, 'teacher', {'student_id': 202, 'origin': origin})
        asyncio.run(screen.handle(update, teacher, 'teacher', 'noteedit', [action]))
        assert session_redis.exists(_key('search', '10104'))
        assert asyncio.run(screen.handle_search(update, teacher))
        keyboard = render.await_args.args[2].inline_keyboard
        token = keyboard[0][0].callback_data.rsplit(':', 1)[1]
        assert read_notes(teacher, 'teacher', 202)['text'] == 'Original'
        show = AsyncMock()
        monkeypatch.setattr(screen, 'show_item', show)
        asyncio.run(screen.handle(update, teacher, 'teacher', 'do', [token]))
        assert show.await_count == 1 and student.notes == 'Edited in bot'
        student.notes = 'x' * 20001
        db.session.commit()
        monkeypatch.setattr('app.telegram.deep_links.student', lambda sid: f'https://example.org/students/{sid}')
        asyncio.run(screen.handle(update, teacher, 'teacher', 'noteedit', [action]))
        keyboard = render.await_args.args[2].inline_keyboard
        assert keyboard[0][0].url == 'https://example.org/students/202'


def test_finished_lesson_prompt_stays_with_owner_and_is_rechecked(app, family, monkeypatch):
    from app.models import Lesson, TelegramDelivery
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.notifications import notify_lesson_finished_for_teacher

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('ENVIRONMENT', 'local')
    with app.app_context():
        lesson = Lesson(student_id=202, teacher_id=104, status='completed', topic='Private topic')
        db.session.add(lesson)
        db.session.commit()
        lid = lesson.lesson_id
        assert notify_lesson_finished_for_teacher(lesson_id=lid, teacher_user_id=105)
        assert notify_lesson_finished_for_teacher(lesson_id=lid, actor_chat_id=10105)
        rows = TelegramDelivery.query.filter_by(kind='teacher_hw_note_reminder').all()
        assert len(rows) == 1 and rows[0].user_id == 104
        assert validate_delivery_freshness(rows[0]) == (True, None)
        lesson.teacher_id = 105
        db.session.commit()
        assert validate_delivery_freshness(rows[0]) == (False, 'lesson_hw_prompt_scope_changed')
        lesson.teacher_id = None
        db.session.commit()
        assert not notify_lesson_finished_for_teacher(lesson_id=lid, teacher_user_id=104)
        assert TelegramDelivery.query.filter_by(kind='teacher_hw_note_reminder').count() == 1


def test_finished_lesson_note_callback_rechecks_private_chat_and_owner(app, family, monkeypatch):
    import asyncio
    from app.models import Lesson
    from app.telegram.handlers import lesson_hw_note_start, lesson_hw_note_receive_remind

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('ENVIRONMENT', 'local')
    with app.app_context():
        lesson = Lesson(student_id=202, teacher_id=104, status='completed', topic='Private topic')
        db.session.add(lesson)
        db.session.commit()
        lid = lesson.lesson_id
        def update(chat_id):
            message = SimpleNamespace(reply_text=AsyncMock(), text='60')
            query = SimpleNamespace(data=f'lesson_hw_note:{lid}', answer=AsyncMock(), message=message)
            return SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id, type='private'),
                                   effective_user=SimpleNamespace(id=chat_id), callback_query=query, message=message)
        other = update(10105)
        context = SimpleNamespace(user_data={})
        asyncio.run(lesson_hw_note_start(other, context))
        assert 'Private topic' not in str(other.message.reply_text.await_args)
        own = update(10104)
        asyncio.run(lesson_hw_note_start(own, context))
        assert 'Private topic' in str(own.message.reply_text.await_args)
        from app.telegram.handlers import _CTX_LESSON_HW_NOTE_TEXT
        context.user_data[_CTX_LESSON_HW_NOTE_TEXT] = 'Private note'
        lesson.teacher_id = 105
        db.session.commit()
        asyncio.run(lesson_hw_note_receive_remind(own, context))
        assert 'Доступ к уроку изменился' in str(own.message.reply_text.await_args)
        from app.models import LessonTeacherHomeworkNote
        assert LessonTeacherHomeworkNote.query.count() == 0


def test_v3_lesson_note_survives_restart_and_rechecks_delivery(app, family, session_redis, monkeypatch):
    import asyncio
    from app.models import Lesson, LessonTeacherHomeworkNote, TelegramDelivery
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.notifications import notify_teacher_homework_note_reminder
    from app.telegram.sessions import _key
    from app.telegram.v3.screens import lesson_note
    from app.telegram.v3.router import handle_text_message

    monkeypatch.setenv('ENVIRONMENT', 'local')
    cards = AsyncMock()
    monkeypatch.setattr('app.telegram.v3.navigation.send_temporary_card', cards)
    with app.app_context():
        lesson = Lesson(student_id=202, teacher_id=104, status='completed', topic='Private topic')
        db.session.add(lesson)
        db.session.commit()
        def update(chat_id, text=''):
            message = SimpleNamespace(reply_text=AsyncMock(), text=text)
            query = SimpleNamespace(data=f'lesson_hw_note:{lesson.lesson_id}', answer=AsyncMock(), message=message)
            return SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id, type='private'),
                effective_user=SimpleNamespace(id=chat_id), effective_message=message,
                callback_query=None if text else query)
        asyncio.run(lesson_note.handle_callback(update(10105), None))
        assert not session_redis.exists(_key('lesson_note', '10105'))
        asyncio.run(lesson_note.handle_callback(update(10104), None))
        teacher = db.session.get(User, 104)
        asyncio.run(handle_text_message(update(10104, 'Private note'), None))
        key = _key('lesson_note', '10104')
        draft = session_redis.get(key)
        assert draft
        assert asyncio.run(lesson_note.handle_input(update(10104, '60'), teacher))
        session_redis.setex(key, 60, draft)
        assert asyncio.run(lesson_note.handle_input(update(10104, '60'), teacher))
        assert cards.await_count == 4
        notes = LessonTeacherHomeworkNote.query.all()
        assert len(notes) == 1 and notes[0].teacher_user_id == 104
        assert notify_teacher_homework_note_reminder(notes[0].note_id)
        delivery = TelegramDelivery.query.filter_by(dedupe_key=f'telegram:homework-note:{notes[0].note_id}').one()
        assert validate_delivery_freshness(delivery) == (True, None)
        lesson.teacher_id = 105
        db.session.commit()
        assert validate_delivery_freshness(delivery) == (False, 'lesson_hw_note_scope_changed')


def init_data(chat_id, *, age=0, nonce=''):
    values = {'auth_date': str(int(time.time()) - age), 'user': json.dumps({'id': chat_id}, separators=(',', ':'))}
    if nonce:
        values['query_id'] = nonce
    check = '\n'.join(f'{key}={value}' for key, value in sorted(values.items()))
    secret = hmac.new(b'WebAppData', TOKEN.encode(), hashlib.sha256).digest()
    values['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


@pytest.fixture
def family(app, monkeypatch):
    monkeypatch.setattr('app.telegram.mini_app._get_bot_token', lambda: TOKEN)
    monkeypatch.setattr('app.telegram.mini_app.is_mini_app_enabled', lambda: True)
    monkeypatch.setattr('app.telegram.mini_app.is_mini_app_pilot_only', lambda: False)
    with app.app_context():
        users = {}
        for uid, role in [(101, 'parent'), (102, 'student'), (103, 'student'), (104, 'teacher'), (105, 'teacher')]:
            user = User(id=uid, username=f'qa-{uid}', role=role, is_active=True)
            db.session.add(user)
            db.session.flush()
            db.session.add(UserProfile(user_id=uid, telegram_chat_id=10000 + uid))
            users[uid] = user
        db.session.add_all([Student(student_id=202, user_id=102, name='Child A', is_active=True),
                            Student(student_id=203, user_id=103, name='Child B', is_active=True)])
        db.session.add_all([FamilyTie(parent_id=101, student_id=102, is_confirmed=True, access_level='full'),
                            FamilyTie(parent_id=101, student_id=103, is_confirmed=True, access_level='schedule_only')])
        now = datetime.now(timezone.utc)
        first = Assignment(title='First', description='Private instructions', assignment_type='homework',
                           created_by_id=104, deadline=now + timedelta(days=1), hide_before_start=False)
        second = Assignment(title='Second', assignment_type='homework', created_by_id=105,
                            deadline=now + timedelta(days=1))
        db.session.add_all([first, second])
        db.session.flush()
        sub = Submission(assignment_id=first.assignment_id, student_id=202, status='GRADED',
                         percentage=80, teacher_feedback='Private until publication')
        foreign = Submission(assignment_id=second.assignment_id, student_id=203, status='ASSIGNED')
        db.session.add_all([sub, foreign])
        db.session.commit()
        yield {'users': users, 'assignment': first.assignment_id, 'other': second.assignment_id,
               'submission': sub.submission_id, 'foreign': foreign.submission_id}


def test_delivery_history_is_scoped_and_never_exposes_message_payload(app, family, monkeypatch):
    import asyncio
    from app.models import TelegramDelivery, UserNotification
    from app.telegram.v3.screens import workspace as bot_workspace
    from app.telegram.workspace import workspace_read

    with app.app_context():
        parent = db.session.get(User, 101)
        def add(kind, sid, role='parent', owner=101, linked=True):
            meta = {'recipient_role': role, 'student_id': sid}
            notification = None
            if linked:
                notification = UserNotification(user_id=owner, kind=kind, title='private title', meta=meta)
                db.session.add(notification)
                db.session.flush()
            delivery = TelegramDelivery(user_id=owner, notification_id=notification.notification_id if notification else None,
                kind=kind, payload={'text': 'private payload', 'meta': meta}, dedupe_key=f'history-{len(db.session.new)}-{kind}-{sid}-{role}-{owner}-{linked}',
                status='sent', attempt_count=2, last_error='private transport detail')
            db.session.add(delivery)
            db.session.flush()
            return delivery.delivery_id

        visible = add('family_learning_comment', 202)
        add('homework_checked', 203)
        schedule = add('lesson_reminder_60', 203, linked=False)
        add('lesson_reminder_60', 999, linked=False)
        add('workspace_digest', 202, role='student', linked=False)
        digest = add('workspace_digest', 202, linked=False)
        add('homework_checked', 202, owner=102)
        db.session.commit()
        result = workspace_read(parent, 'parent', 'delivery_history', {})
        assert {item['id'] for item in result['items']} == {visible, schedule, digest}
        assert all('попыток: 2' in item['subtitle'] and item['badge'] == 'Отправлено' for item in result['items'])
        assert 'private' not in json.dumps(result, ensure_ascii=False)
        render = AsyncMock()
        monkeypatch.setattr(bot_workspace, 'render_screen', render)
        monkeypatch.setattr(bot_workspace, '_put', lambda *args, **kwargs: 'a' * 16)
        asyncio.run(bot_workspace.show_list(None, parent, 'parent', 'delivery_history'))
        _, text, keyboard = render.await_args.args
        assert 'Доставка Telegram' in text
        assert 'private' not in str(keyboard)
        assert any('Создано' in button.text for row in keyboard.inline_keyboard for button in row)
        FamilyTie.query.filter_by(parent_id=101, student_id=102).first().is_confirmed = False
        db.session.commit()
        assert {item['id'] for item in workspace_read(parent, 'parent', 'delivery_history', {})['items']} == {schedule, digest}


def test_family_comments_are_explicit_scoped_replayable_and_revocable(app, family, monkeypatch):
    from app.family_comments import CommentError, list_comments, publish_comment, revoke_comment
    from app.models import TelegramDelivery, UserNotification
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.notification_templates import workspace_notification_target
    from app.telegram.workspace import WorkspaceError, workspace_command, workspace_read

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        db.session.get(Student, 203).mentor_id = 105
        db.session.commit()
        teacher, other, parent = (db.session.get(User, uid) for uid in (104, 105, 101))
        payload = {'student_id': 202, 'body': 'For the family only', 'confirmed': True,
                   'idempotency_key': 'family-comment-request-0001'}
        first = workspace_command(teacher, 'teacher', 'family_comment.publish', payload)
        assert not first['replay']
        assert workspace_command(teacher, 'teacher', 'family_comment.publish', payload)['replay']
        assert [c['body'] for c in list_comments(parent, 'parent')] == ['For the family only']
        assert workspace_read(parent, 'parent', 'family_comments', {})['items'][0]['id'] == first['id']
        with pytest.raises(CommentError):
            list_comments(parent, 'parent', 203)
        with pytest.raises(CommentError):
            publish_comment(other, 202, 'Unauthorized', 'another-request-0001')
        with pytest.raises(CommentError):
            publish_comment(teacher, 202, 'Changed', payload['idempotency_key'])
        with pytest.raises(WorkspaceError):
            workspace_command(parent, 'parent', 'family_comment.publish', payload)
        with pytest.raises(CommentError):
            revoke_comment(other, first['id'])
        publish_comment(other, 203, 'Schedule-only child', 'another-request-0002')
        db.session.commit()
        assert len(list_comments(parent, 'parent')) == 1
        note = UserNotification.query.filter_by(user_id=101, kind='family_learning_comment').one()
        assert note.body is None and note.meta['comment_id'] == first['id']
        delivery = TelegramDelivery.query.filter_by(user_id=101, kind='family_learning_comment').one()
        assert validate_delivery_freshness(delivery) == (True, None)
        assert workspace_notification_target(101, 'parent', delivery.kind, delivery.payload['meta']) == {
            'context': 'parent', 'section': 'family_comments', 'child_id': 202}
        tie = FamilyTie.query.filter_by(parent_id=101, student_id=102).one()
        tie.access_level = 'schedule_only'
        db.session.commit()
        assert list_comments(parent, 'parent') == []
        assert validate_delivery_freshness(delivery) == (False, 'family_scope_changed')
        tie.access_level = 'full'
        db.session.commit()
        workspace_command(teacher, 'teacher', 'family_comment.revoke', {
            'id': first['id'], 'confirmed': True, 'idempotency_key': 'family-comment-revoke-0001'})
        assert list_comments(parent, 'parent') == []
        assert validate_delivery_freshness(delivery) == (False, 'family_comment_revoked')
        assert workspace_notification_target(101, 'parent', delivery.kind, delivery.payload['meta']) is None


def test_family_comment_web_uses_the_same_permissions_and_publications(app, family, monkeypatch):
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        db.session.commit()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['_user_id'] = '104'
            session['_fresh'] = True
        response = client.post('/family/learning-comments', data={
            'role': 'teacher', 'student_id': '202', 'action': 'publish', 'confirmed': 'yes',
            'body': '<Family comment>', 'request_key': 'web-family-comment-0001'})
        assert response.status_code == 302
        assert client.get('/family/learning-comments?role=teacher&student_id=203').status_code == 404
        with client.session_transaction() as session:
            session['_user_id'] = '101'
        response = client.get('/family/learning-comments?role=parent&student_id=202')
        assert response.status_code == 200 and b'&lt;Family comment&gt;' in response.data
        assert client.get('/family/learning-comments?role=parent&student_id=203').status_code == 404


def test_family_comment_sandbox_does_not_notify_or_expose_non_qa_parents(app, family, monkeypatch):
    from app.family_comments import CommentError, list_comments, publish_comment
    from app.models import UserNotification
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    with app.app_context():
        for uid in (102, 104):
            user = db.session.get(User, uid)
            user.is_qa_pool = True
            user.username = f'oristera-telegram-qa-{uid}'
        db.session.get(Student, 202).mentor_id = 104
        db.session.commit()
        publish_comment(db.session.get(User, 104), 202, 'Synthetic comment', 'sandbox-comment-0001')
        db.session.commit()
        assert not UserNotification.query.filter_by(user_id=101, kind='family_learning_comment').first()
        with pytest.raises(CommentError):
            list_comments(db.session.get(User, 101), 'parent', 202)


def detail(app, uid, assignment, **extra):
    with app.test_client() as client:
        return client.post('/tg-app/api/student/assignment/detail', json={
            'init_data': init_data(10000 + uid), 'assignment_id': assignment, **extra})


def test_parent_scope_uses_account_link_and_access_level(app, family):
    assert parent_students(family['users'][101]) == {202: 'full', 203: 'schedule_only'}
    assert parent_students(family['users'][101], 'learning') == {202: 'full'}
    assert detail(app, 101, family['assignment'], student_id=202).status_code == 200
    assert detail(app, 101, family['other'], student_id=203).status_code == 404
    assert detail(app, 101, family['assignment'], student_id=102).status_code == 404


def test_role_selection_survives_redis_loss_and_rechecks_revocation(app, family, session_redis):
    from app.models import UserRole

    with app.app_context():
        db.session.add(UserRole(user_id=104, role='admin'))
        db.session.commit()
    with app.test_client() as client:
        def authorize(nonce):
            response = client.post('/tg-app/api/session', json={'init_data': init_data(10104, nonce=nonce)})
            assert response.status_code == 200
            return {'Authorization': 'Bearer ' + response.json['token']}

        headers = authorize('before')
        response = client.post('/tg-app/api/context/switch', headers=headers, json={'active_context': 'admin'})
        assert response.status_code == 200 and response.json['active_context'] == 'admin'
        session_redis.flushdb()
        headers = authorize('after')
        home = client.post('/tg-app/api/workspace', headers=headers, json={'section': 'home'})
        assert home.status_code == 200 and home.json['context'] == 'admin'
        with app.app_context():
            UserRole.query.filter_by(user_id=104, role='admin').delete()
            db.session.commit()
        home = client.post('/tg-app/api/workspace', headers=headers, json={'section': 'home'})
        assert home.status_code == 200 and home.json['context'] == 'teacher'
        denied = client.post('/tg-app/api/workspace', headers=headers, json={'section': 'users', 'context': 'admin'})
        assert denied.status_code == 403


def test_assignment_detail_denies_foreign_objects_and_unpublished_results(app, family):
    response = detail(app, 102, family['assignment'])
    assert response.status_code == 200
    assert response.json['submission']['percentage'] is None
    assert response.json['submission']['teacher_comment'] is None
    assert detail(app, 102, family['other']).status_code == 404
    assert detail(app, 104, family['other'], submission_id=family['foreign']).status_code == 404
    assert detail(app, 104, family['assignment'], submission_id=family['foreign']).status_code == 404
    assert detail(app, 105, family['assignment'], submission_id=family['submission']).status_code == 404
    assert detail(app, 102, 'bad-id').status_code == 404


def test_revoked_link_and_inactive_account_cannot_read(app, family):
    FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'is_confirmed': False})
    family['users'][102].is_active = False
    db.session.commit()
    assert detail(app, 101, family['assignment'], student_id=202).status_code == 404
    assert detail(app, 102, family['assignment']).status_code == 404


def test_direct_lesson_detail_returns_current_scoped_actions(app, family, session_redis):
    from app.models import Lesson

    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        db.session.get(Student, 203).mentor_id = 105
        now = datetime.now(timezone.utc)
        own = Lesson(student_id=202, teacher_id=104, topic='Direct lesson', status='planned',
                     lesson_date=now + timedelta(days=1), duration=45)
        other = Lesson(student_id=203, teacher_id=105, topic='Other lesson', status='planned',
                       lesson_date=now + timedelta(days=2), duration=60)
        db.session.add_all([own, other]); db.session.commit()
        own_id, other_id = own.lesson_id, other.lesson_id

    with app.test_client() as client:
        headers = {}
        def view(uid, role, lesson_id):
            if uid not in headers:
                token = client.post('/tg-app/api/session', json={'init_data': init_data(10000 + uid)}).json['token']
                headers[uid] = {'Authorization': 'Bearer ' + token}
            return client.post('/tg-app/api/workspace', headers=headers[uid],
                               json={'context': role, 'section': 'entity_detail', 'kind': 'schedule', 'id': lesson_id})

        teacher = view(104, 'teacher', own_id)
        assert teacher.status_code == 200 and teacher.json['can_edit'] is True
        assert teacher.json['topic'] == 'Direct lesson' and teacher.json['starts_at'] and teacher.json['duration'] == 45
        assert view(105, 'teacher', own_id).status_code == 404
        assert view(102, 'student', own_id).json['can_edit'] is False
        parent = view(101, 'parent', other_id)
        assert parent.status_code == 200 and parent.json['can_edit'] is False and 'url' not in parent.json
        with app.app_context():
            db.session.get(Lesson, own_id).status = 'completed'; db.session.commit()
        assert view(104, 'teacher', own_id).json['can_edit'] is False


def test_teacher_lesson_commands_are_scoped_atomic_and_replayable(app, family, session_redis):
    from zoneinfo import ZoneInfo
    from core.db_models import TeacherWeeklyAvailability
    from app.models import Lesson, UserNotification
    from app.telegram.command_store import TelegramCommandReceipt
    from app.utils.timezone import format_utc_iso_z

    with app.app_context():
        student = db.session.get(Student, 202)
        student.mentor_id = 104
        db.session.add(TeacherWeeklyAvailability(teacher_id=104, weekday=0, start_time='08:00', end_time='22:00'))
        for day in range(1, 7):
            db.session.add(TeacherWeeklyAvailability(teacher_id=104, weekday=day, start_time='08:00', end_time='22:00'))
        db.session.commit()
    day = (datetime.now(ZoneInfo('Europe/Moscow')) + timedelta(days=3)).date().isoformat()
    with app.test_client() as client:
        def auth(uid):
            token = client.post('/tg-app/api/session', json={'init_data': init_data(10000 + uid)}).json['token']
            return {'Authorization': 'Bearer ' + token}
        teacher, other = auth(104), auth(105)
        def cmd(headers, action, data):
            return client.post('/tg-app/api/workspace/command', headers=headers,
                               json={'context': 'teacher', 'action': action, 'data': data})
        data = {'student_id': 202, 'topic': 'Synthetic lesson', 'local_date': day, 'local_time': '12:00',
                'duration': 60, 'confirmed': True, 'idempotency_key': 'lesson-create-qa-12345'}
        assert cmd(other, 'lesson.create', data).status_code == 404
        created = cmd(teacher, 'lesson.create', data)
        assert created.status_code == 200, created.json
        lid = created.json['id']
        assert cmd(teacher, 'lesson.create', data).json['replay'] is True
        assert cmd(teacher, 'lesson.create', {**data, 'topic': 'Changed'}).status_code == 409
        assert cmd(teacher, 'lesson.create', {**data, 'idempotency_key': 'lesson-create-qa-67890'}).status_code == 409
        with app.app_context():
            lesson = db.session.get(Lesson, lid)
            start = format_utc_iso_z(lesson.lesson_date)
            assert TelegramCommandReceipt.query.filter_by(user_id=104).count() == 1
            assert UserNotification.query.filter_by(user_id=102, kind='lesson_scheduled').count() == 1
        change = {'id': lid, 'expected_start': start, 'local_date': day, 'local_time': '14:00',
                  'confirmed': True, 'idempotency_key': 'lesson-change-qa-12345'}
        assert cmd(other, 'lesson.reschedule', change).status_code == 404
        assert cmd(teacher, 'lesson.reschedule', change).status_code == 200
        assert cmd(teacher, 'lesson.reschedule', change).json['replay'] is True
        assert cmd(teacher, 'lesson.cancel', {**change, 'idempotency_key': 'lesson-cancel-qa-12345'}).status_code == 409
        with app.app_context():
            start = format_utc_iso_z(db.session.get(Lesson, lid).lesson_date)
        cancel = {'id': lid, 'expected_start': start, 'confirmed': True, 'idempotency_key': 'lesson-cancel-qa-67890'}
        assert cmd(teacher, 'lesson.cancel', cancel).status_code == 200
        assert cmd(teacher, 'lesson.cancel', cancel).json['replay'] is True
        with app.app_context():
            assert db.session.get(Lesson, lid).status == 'cancelled'


def test_teacher_recurring_lessons_use_platform_series_and_replay(app, family, session_redis):
    from zoneinfo import ZoneInfo
    from core.db_models import RecurringLessonSlot, TeacherWeeklyAvailability
    from app.models import Lesson, UserNotification

    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        for day in range(7):
            db.session.add(TeacherWeeklyAvailability(teacher_id=104, weekday=day,
                                                      start_time='08:00', end_time='22:00'))
        db.session.commit()
    start = datetime.now(ZoneInfo('Europe/Moscow')).date() + timedelta(days=3)
    with app.test_client() as client:
        token = client.post('/tg-app/api/session', json={'init_data': init_data(10104)}).json['token']
        headers = {'Authorization': 'Bearer ' + token}
        data = {'student_id': 202, 'topic': 'QA series', 'local_date': start.isoformat(), 'local_time': '12:00',
                'end_date': (start + timedelta(days=15)).isoformat(), 'duration': 60, 'recurring': True,
                'confirmed': True, 'idempotency_key': 'qa-recurring-series-123456'}
        def create(payload):
            return client.post('/tg-app/api/workspace/command', headers=headers,
                               json={'context': 'teacher', 'action': 'lesson.create', 'data': payload})
        result = create(data)
        assert result.status_code == 200, result.json
        assert result.json['created_count'] == 3
        assert create(data).json['replay'] is True
        assert create({**data, 'idempotency_key': 'qa-recurring-series-654321'}).status_code == 409
        with app.app_context():
            slot = db.session.get(RecurringLessonSlot, result.json['id'])
            assert slot.owner_user_id == 104 and slot.student_id == 202
            assert Lesson.query.filter_by(recurring_slot_id=slot.slot_id).count() == 3
            assert UserNotification.query.filter_by(user_id=102, kind='lesson_batch_scheduled').count() == 1


def test_student_work_and_teacher_review_follow_platform_lifecycle(app, family, session_redis, tmp_path):
    import io
    from app.models import AssignmentTask, Answer, Tasks
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        assignment = db.session.get(Assignment, family['assignment'])
        assignment.hide_before_start = True
        sub = db.session.get(Submission, family['submission'])
        sub.status = 'ASSIGNED'
        task = Tasks(task_number=1, content_html='<p>Explain the result</p><script>hidden</script>',
                     answer='private answer', answer_spec={'type': 'long_answer'})
        db.session.add(task); db.session.flush()
        link = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id,
                              max_score=5, requires_manual_grading=True)
        db.session.add(link); db.session.commit()
        tid = link.assignment_task_id
    db.session.expire_all()
    app.config['ANSWER_ATTACHMENTS_ROOT'] = str(tmp_path / 'answers')
    with app.test_client() as client:
        def auth(uid):
            tok = client.post('/tg-app/api/session', json={'init_data': init_data(10000 + uid)}).json['token']
            return {'Authorization': 'Bearer ' + tok}
        student, teacher, parent, other = (auth(i) for i in (102, 104, 101, 103))
        aid, sid = family['assignment'], family['submission']
        def detail(headers, role):
            return client.post('/tg-app/api/workspace', headers=headers, json={'context': role, 'section': 'work_detail',
                'assignment_id': aid, 'submission_id': sid, 'student_id': 202})
        def cmd(headers, role, action, data):
            return client.post('/tg-app/api/workspace/command', headers=headers,
                               json={'context': role, 'action': action, 'data': data})
        before = detail(student, 'student').json
        assert before['tasks'] == [] and before['can_start']
        assert detail(other, 'student').status_code == 404
        assert detail(parent, 'parent').json['tasks'] == []
        assert cmd(student, 'student', 'work.start', {'id': sid, 'version': before['version']}).status_code == 200
        active = detail(student, 'student').json
        assert active['tasks'][0]['text'] == 'Explain the result'
        assert 'private answer' not in str(active)
        assert cmd(student, 'student', 'work.save', {'id': sid, 'version': active['version'],
                   'answers': {str(tid + 9999): 'bad'}}).status_code == 400
        saved = cmd(student, 'student', 'work.save', {'id': sid, 'version': active['version'], 'answers': {str(tid): 'My answer'}})
        assert saved.status_code == 200, saved.json
        assert saved.json['version'] == detail(student, 'student').json['version']
        assert cmd(student, 'student', 'work.save', {'id': sid, 'version': active['version'], 'answers': {str(tid): 'stale'}}).status_code == 409
        upload = client.post(f'/tg-app/api/workspace/work/{sid}/upload', headers=student,
                             data={'context': 'student', 'task_id': str(tid), 'file': (io.BytesIO(b'notes'), 'notes.txt')})
        assert upload.status_code == 200, upload.json
        name, version = upload.json['file']['filename'], upload.json['version']
        assert client.post(f'/tg-app/api/workspace/work/{sid}/file', headers=other,
                           json={'context': 'student', 'filename': name}).status_code == 404
        assert client.post(f'/tg-app/api/workspace/work/{sid}/file', headers=teacher,
                           json={'context': 'teacher', 'filename': name}).data == b'notes'
        assert cmd(student, 'student', 'work.submit', {'id': sid, 'version': version, 'confirmed': True}).status_code == 200
        from app.models import UserNotification
        with app.app_context():
            assert UserNotification.query.filter_by(user_id=104, kind='teacher_homework_submitted').count() == 1
            assert UserNotification.query.filter_by(user_id=101, kind='homework_submitted').count() == 1
        review = detail(teacher, 'teacher').json
        assert review['can_review'] and review['tasks'][0]['value'] == 'My answer'
        payload = {'id': sid, 'version': review['version'], 'mode': 'publish', 'confirmed': True,
                   'idempotency_key': 'review-command-qa-12345', 'feedback': 'Well done',
                   'scores': [{'assignment_task_id': tid, 'score': 4, 'comment': 'Good'}]}
        result = cmd(teacher, 'teacher', 'work.review', payload)
        assert result.status_code == 200, result.json
        assert cmd(teacher, 'teacher', 'work.review', payload).json['replay'] is True
        assert detail(student, 'student').json['percentage'] == 80
        assert detail(parent, 'parent').json['tasks'] == []
        with app.app_context():
            assert Answer.query.filter_by(submission_id=sid, assignment_task_id=tid).one().score == 4


def test_bot_answer_numbers_follow_original_task_order(app, monkeypatch):
    import asyncio
    from app.telegram.v3.screens import work_answers, workspace
    detail = {'title': 'QA', 'id': 1, 'version': 'v', 'can_submit': False, 'tasks': [
        {'id': 1, 'editable': True, 'type': 'matching', 'text': 'Match', 'value': ''},
        {'id': 2, 'editable': True, 'type': 'short_answer', 'text': 'Answer', 'value': ''}]}
    monkeypatch.setattr(work_answers, '_detail', lambda *args: detail)
    monkeypatch.setattr(workspace, '_put', lambda *args: 'token')
    render = AsyncMock()
    monkeypatch.setattr(work_answers, 'render_screen', render)
    asyncio.run(work_answers.show_answers(None, SimpleNamespace(id=1), 'student',
                                           {'assignment_id': 1, 'submission_id': 1}))
    buttons = render.call_args.args[2].inline_keyboard
    assert any(button.text == 'Ответить · 2' for row in buttons for button in row)


def test_bot_text_answers_save_and_submit_with_conflict_protection(app, family, session_redis):
    import asyncio
    from app.models import Answer, AssignmentTask, Tasks
    from app.telegram.v3 import navigation as nav, router
    from app.telegram.workspace import workspace_command, workspace_read

    with app.app_context():
        assignment = db.session.get(Assignment, family['assignment'])
        assignment.hide_before_start = True
        sub = db.session.get(Submission, family['submission'])
        sub.status = 'ASSIGNED'
        task = Tasks(task_number=1, content_html='<p>Explain the result</p>',
                     answer_spec={'type': 'long_answer'})
        db.session.add(task); db.session.flush()
        link = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id,
                              max_score=5, requires_manual_grading=True, order_index=0)
        choice = Tasks(task_number=2, content_html='Choose one',
                       answer_spec={'type': 'single_choice', 'options': ['A', 'B']})
        multi = Tasks(task_number=3, content_html='Choose several',
                      answer_spec={'type': 'multiple_choice', 'options': ['A', 'B', 'C']})
        db.session.add_all([link, choice, multi]); db.session.flush()
        choice_link = AssignmentTask(assignment_id=assignment.assignment_id, task_id=choice.task_id,
                                     max_score=1, order_index=1)
        multi_link = AssignmentTask(assignment_id=assignment.assignment_id, task_id=multi.task_id,
                                    max_score=1, order_index=2)
        db.session.add_all([choice_link, multi_link]); db.session.commit()
        aid, sid, tid = assignment.assignment_id, sub.submission_id, link.assignment_task_id

        class Bot:
            def __init__(self):
                self.messages = {}

            async def send_message(self, chat_id, **kwargs):
                mid = len(self.messages) + 1
                self.messages[mid] = kwargs
                return SimpleNamespace(message_id=mid)

            async def edit_message_text(self, chat_id, message_id, **kwargs):
                self.messages[message_id] = kwargs

        class Query:
            def __init__(self, data, mid):
                self.data, self.message = data, SimpleNamespace(message_id=mid)

            async def answer(self, *args, **kwargs):
                pass

        bot, context = Bot(), SimpleNamespace(user_data={})
        chat = 10102

        def update(query=None, text='/menu'):
            message = SimpleNamespace(text=text, message_id=query.message.message_id if query else 0)
            return SimpleNamespace(effective_chat=SimpleNamespace(id=chat, type='private'),
                effective_user=SimpleNamespace(id=chat), callback_query=query, effective_message=message,
                message=message, get_bot=lambda: bot)

        def route(prefix=None, label=None):
            mid = nav.get_state(chat)['message_id']
            return next(button.callback_data for row in bot.messages[mid]['reply_markup'].inline_keyboard
                        for button in row if button.callback_data and
                        ((prefix and button.callback_data.startswith(prefix)) or
                         (label and (button.text == label or button.text.startswith(label + ' · ')))))

        async def click(prefix=None, label=None):
            mid = nav.get_state(chat)['message_id']
            await router.handle_v3_callback(update(Query(route(prefix, label), mid)), context)

        async def exercise():
            await router.handle_menu_command(update(), context)
            await click('v3:work:list:homework:1')
            await click(label='First')
            await click('v3:work:confirm:')
            await click('v3:work:do:')
            await click('v3:work:answer:')
            await router.handle_text_message(update(text='My answer'), context)
            assert Answer.query.filter_by(submission_id=sid, assignment_task_id=tid).one().value == 'My answer'

            await click(label='Ответить · 2')
            await click(label='Выбрать · 2')
            assert Answer.query.filter_by(submission_id=sid, assignment_task_id=choice_link.assignment_task_id).one().value == 'B'
            await click(label='Ответить · 3')
            await click(label='Выбрать · 1')
            await click(label='Ответить · 3')
            await click(label='Выбрать · 3')
            import json
            assert json.loads(Answer.query.filter_by(submission_id=sid,
                assignment_task_id=multi_link.assignment_task_id).one().value) == ['A', 'C']

            await click('v3:work:answer:')
            work = workspace_read(family['users'][102], 'student', 'work_detail',
                                  {'assignment_id': aid, 'submission_id': sid})
            workspace_command(family['users'][102], 'student', 'work.save',
                              {'id': sid, 'version': work['version'], 'answers': {str(tid): 'Other device'}})
            await router.handle_text_message(update(text='Stale answer'), context)
            assert Answer.query.filter_by(submission_id=sid, assignment_task_id=tid).one().value == 'Other device'
            await router.handle_menu_command(update(), context)
            await click('v3:work:list:homework:1')
            await click(label='First')
            await click('v3:work:answers:')
            await click('v3:work:confirm:')
            await click('v3:work:do:')
            assert db.session.get(Submission, sid).status not in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED'}

        asyncio.run(exercise())


def test_teacher_assignment_builder_uses_scoped_bank_and_is_idempotent(app, family, session_redis, monkeypatch):
    from app.models import Tasks, TaskTemplate
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        shared = Tasks(task_number=1, content_html='Public exercise', ingest_status='ready', is_active=True)
        private = Tasks(task_number=2, content_html='Private exercise', created_by_id=105,
                        ingest_status='ready', is_active=True)
        db.session.add_all([shared, private])
        db.session.add(TaskTemplate(name='Other template', template_type='homework', created_by=105, is_active=True))
        db.session.commit()
        shared_id, private_id = shared.task_id, private.task_id
    db.session.expire_all()
    with app.test_client() as client:
        token = client.post('/tg-app/api/session', json={'init_data': init_data(10104)}).json['token']
        headers = {'Authorization': 'Bearer ' + token}
        def read(mode):
            return client.post('/tg-app/api/workspace', headers=headers,
                               json={'context': 'teacher', 'section': 'homework', 'mode': mode})
        def create(payload):
            return client.post('/tg-app/api/workspace/command', headers=headers,
                               json={'context': 'teacher', 'action': 'work.create', 'data': payload})
        assert [x['id'] for x in read('bank').json['items']] == [shared_id]
        assert read('templates').json['items'] == []
        tomorrow = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
        payload = {'title': 'QA work', 'date': tomorrow, 'time': '12:00', 'student_ids': [202],
                   'tasks': [{'id': shared_id, 'max_score': 3}], 'confirmed': True,
                   'idempotency_key': 'qa-assignment-create-123456'}
        assert create({**payload, 'student_ids': [203]}).status_code == 404
        assert create({**payload, 'tasks': [{'id': private_id, 'max_score': 1}]}).status_code == 404
        response = create(payload)
        assert response.status_code == 200, response.json
        assert create(payload).json['replay'] is True
        conflict = create({**payload, 'title': 'Repeated work', 'idempotency_key': 'qa-assignment-repeat-123456'})
        assert conflict.status_code == 409 and conflict.json['error'] == 'task_exposure_conflict'
        monkeypatch.setattr('app.task_bank.exposure.assert_tasks_available', lambda *args: None)
        late_conflict = create({**payload, 'title': 'Late repeat', 'idempotency_key': 'qa-assignment-late-123456'})
        assert late_conflict.status_code == 409 and late_conflict.json['error'] == 'task_exposure_conflict'
        with app.app_context():
            assignment = db.session.get(Assignment, response.json['id'])
            assert assignment.created_by_id == 104 and len(assignment.tasks) == 1
            assert Submission.query.filter_by(assignment_id=assignment.assignment_id, student_id=202).count() == 1
            assert Assignment.query.filter_by(title='Repeated work').count() == 0
            assert Assignment.query.filter_by(title='Late repeat').count() == 0


def test_digest_schedules_deduplicate_and_recheck_family_scope(app, family, session_redis):
    from app.models import TelegramDelivery, UserProfile
    from app.telegram.digests import (TelegramDigestPreference, build_digest, digest_allowed, due_day,
                                      produce_digests, set_preference)
    from zoneinfo import ZoneInfo
    with app.app_context():
        parent = db.session.get(User, 101)
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        wall = now.astimezone(ZoneInfo('Europe/Moscow')).strftime('%H:%M')
        profile = UserProfile.query.filter_by(user_id=101).one()
        profile.timezone = 'Europe/Moscow'
        profile.tg_quiet_hours_start = profile.tg_quiet_hours_end = None
        db.session.commit()
        set_preference(parent, 'parent', {'period': 'morning', 'time': wall, 'weekday': 0, 'enabled': True})
        row = TelegramDigestPreference.query.filter_by(user_id=101).one()
        day = due_day(row, profile, parent, now)
        assert day == now.astimezone(ZoneInfo('Europe/Moscow')).date()
        summary = build_digest(parent, 'parent', 'morning', day)
        assert 'Активных работ: 1' not in summary['text']  # graded work is not active
        assert produce_digests(now) == 1
        assert produce_digests(now) == 0
        delivery = TelegramDelivery.query.filter_by(user_id=101, kind='workspace_digest').one()
        meta = delivery.payload['meta']
        assert digest_allowed(101, meta)
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'is_confirmed': False})
        db.session.commit()
        assert not digest_allowed(101, meta)
        from app.telegram.delivery import validate_delivery_freshness
        assert validate_delivery_freshness(delivery) == (False, 'digest_scope_changed')
        set_preference(parent, 'parent', {'period': 'morning', 'time': wall, 'weekday': 0, 'enabled': False})
        assert produce_digests(now) == 0


def test_digest_links_prioritize_scoped_actionable_objects(app, family):
    from app.models import Lesson, PlatformBugReport, Tasks
    from app.telegram.digests import build_digest
    with app.app_context():
        now = datetime.now(timezone.utc)
        db.session.get(Student, 202).mentor_id = 104
        db.session.get(Student, 203).mentor_id = 105
        db.session.add_all([
            Lesson(student_id=202, teacher_id=104, topic='Algebra <QA>', status='planned',
                   lesson_date=now + timedelta(hours=2)),
            Lesson(student_id=203, teacher_id=105, topic='Other lesson', status='planned',
                   lesson_date=now + timedelta(hours=1)),
        ])
        overdue = Assignment(title='Deadline <QA>', assignment_type='homework', created_by_id=104,
                             deadline=now - timedelta(hours=1))
        foreign = Assignment(title='Private other', assignment_type='homework', created_by_id=105,
                             deadline=now - timedelta(hours=2))
        db.session.add_all([overdue, foreign]); db.session.flush()
        sub = Submission(assignment_id=overdue.assignment_id, student_id=202, status='ASSIGNED')
        db.session.add_all([sub, Submission(assignment_id=foreign.assignment_id, student_id=203, status='ASSIGNED')])
        admin = User(id=106, username='qa-admin', role='admin', is_active=True)
        report = PlatformBugReport(user_id=102, description='QA', status='new')
        task = Tasks(task_number=1, content_html='QA', is_active=True)
        protected = Tasks(task_number=2, content_html='Protected', is_active=True,
                          answer_spec={'synthetic_course_skill_binding': True})
        db.session.add_all([admin, report, task, protected]); db.session.commit()
        day = now.date()
        student = build_digest(db.session.get(User, 102), 'student', 'morning', day)
        assert student['section'] == 'homework'
        assert student['target_ids']['submission_id'] == sub.submission_id
        assert 'Deadline &lt;QA&gt;' in student['text'] and 'Private other' not in student['text']
        parent = build_digest(db.session.get(User, 101), 'parent', 'morning', day)
        assert parent['section'] == 'homework' and parent['target_ids'] == {'child_id': 202}
        assert 'Child A' in parent['text'] and 'Private other' not in parent['text']
        teacher = build_digest(db.session.get(User, 104), 'teacher', 'morning', day)
        assert teacher['section'] == 'students' and teacher['target_ids'] == {'item_id': 202}
        assert 'Algebra &lt;QA&gt;' in teacher['text'] and 'Other lesson' not in teacher['text']
        admin_digest = build_digest(admin, 'admin', 'morning', day)
        assert admin_digest['section'] == 'problems' and admin_digest['target_ids'] == {'item_id': report.id}
        assert 'Задач на модерации: 1' in admin_digest['text']


def test_teacher_digest_free_slots_respect_schedule_and_exceptions(app, family, monkeypatch):
    from app.models import Lesson
    from app.schedule import telegram_commands
    from app.schedule.telegram_commands import free_slots
    from app.telegram.digests import build_digest
    from core.db_models import TeacherScheduleException, TeacherWeeklyAvailability

    now = datetime(2026, 12, 21, 6, tzinfo=timezone.utc)
    monkeypatch.setattr('app.schedule.telegram_commands.utc_now', lambda: now)
    monkeypatch.setattr('app.telegram.digests.utc_now', lambda: now)
    checked = []
    check_conflict = telegram_commands.check_tutor_conflict_isolated
    def track_conflicts(*args):
        checked.append(args)
        return check_conflict(*args)
    monkeypatch.setattr(telegram_commands, 'check_tutor_conflict_isolated', track_conflicts)
    with app.app_context():
        teacher, other = db.session.get(User, 104), db.session.get(User, 105)
        teacher.timezone_iana = other.timezone_iana = 'Europe/Moscow'
        db.session.add(TeacherWeeklyAvailability(teacher_id=104, weekday=now.weekday(),
            start_time='09:00', end_time='15:00'))
        db.session.add_all([
            Lesson(teacher_id=104, student_id=202, lesson_date=now, duration=60, status='planned'),
            Lesson(teacher_id=105, student_id=203, lesson_date=now + timedelta(hours=1),
                   duration=60, status='planned'),
        ])
        db.session.commit()
        request = {'date': now.date().isoformat(), 'duration': 60}
        assert free_slots(teacher, request, limit=3, spaced=True) == ['10:00', '11:00', '12:00']
        assert len(checked) == 3  # Occupied candidates use the preloaded intervals.
        digest = build_digest(teacher, 'teacher', 'morning', now.date())
        assert 'Свободные окна сегодня (60 мин): 10:00, 11:00, 12:00' in digest['text']
        assert 'Свободные окна' not in build_digest(teacher, 'teacher', 'weekly', now.date())['text']
        exception = TeacherScheduleException(teacher_id=104, exception_date=now.date(),
            exception_type='custom_hours', start_time='11:00', end_time='14:00')
        db.session.add(exception)
        db.session.commit()
        assert free_slots(teacher, request, limit=3, spaced=True) == ['11:00', '12:00', '13:00']
        exception.exception_type = 'unavailable'
        db.session.commit()
        assert free_slots(teacher, request, limit=3, spaced=True) == []
        assert 'Свободные окна' not in build_digest(teacher, 'teacher', 'morning', now.date())['text']
        db.session.add(TeacherScheduleException(teacher_id=105, exception_date=now.date(),
            exception_type='extra_available', start_time='10:00', end_time='13:00'))
        db.session.commit()
        assert free_slots(other, request, limit=3, spaced=True) == ['11:00', '12:00']


def test_teacher_start_notifies_only_the_lesson_student_and_rechecks_delivery(app, family, session_redis, monkeypatch):
    from app.models import Lesson, TelegramDelivery, UserNotification
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.lesson_events import queue_student_lesson_started
    from app.telegram.notifications import notify_lesson_started_for_lesson
    from app.telegram.user_notify import set_user_notification_preference

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_MINI_APP_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_MINI_APP_URL', 'https://example.invalid/tg-app')
    with app.app_context():
        lesson = Lesson(teacher_id=104, student_id=202, topic='Алгебра <QA>',
            lesson_date=datetime.now(timezone.utc), duration=60, status='in_progress')
        db.session.add(lesson)
        db.session.commit()
        assert not queue_student_lesson_started(lesson, 105)
        assert not queue_student_lesson_started(lesson, 102)
        notify_lesson_started_for_lesson(lesson.lesson_id, actor_user_id=104)
        notify_lesson_started_for_lesson(lesson.lesson_id, actor_user_id=104)
        assert UserNotification.query.filter_by(user_id=102, kind='lesson_started_student').count() == 1
        delivery = TelegramDelivery.query.filter_by(user_id=102, kind='lesson_started_student').one()
        assert delivery.payload['meta']['lesson_id'] == lesson.lesson_id
        link = delivery.payload['reply_markup']['inline_keyboard'][0][0]['web_app']['url']
        assert f'item_id={lesson.lesson_id}' in link
        assert '&lt;QA&gt;' in delivery.payload['text']
        assert validate_delivery_freshness(delivery) == (True, None)
        student = db.session.get(User, 102)
        student.custom_permissions = {'schedule.view': False}
        db.session.commit()
        assert validate_delivery_freshness(delivery) == (False, 'lesson_start_scope_changed')
        student.custom_permissions = {}
        lesson.status = 'completed'
        db.session.commit()
        assert validate_delivery_freshness(delivery) == (False, 'lesson_start_scope_changed')
        set_user_notification_preference(102, 'student', 'lesson_started_student', False)
        now = datetime.now(timezone.utc)
        stale = Lesson(teacher_id=104, student_id=202, status='in_progress', duration=60,
                       started_at=now - timedelta(hours=2))
        fresh = Lesson(teacher_id=104, student_id=202, status='in_progress', duration=60, started_at=now)
        db.session.add_all([stale, fresh])
        db.session.commit()
        assert not queue_student_lesson_started(stale, 104)
        assert queue_student_lesson_started(fresh, 104)
        assert UserNotification.query.filter_by(user_id=102, kind='lesson_started_student').count() == 2
        assert TelegramDelivery.query.filter_by(user_id=102, kind='lesson_started_student').count() == 1


def test_lesson_start_notification_respects_feature_flag_and_sandbox_scope(app, family, monkeypatch):
    from app.models import Lesson, UserNotification
    from app.telegram.lesson_events import queue_student_lesson_started

    with app.app_context():
        lesson = Lesson(teacher_id=104, student_id=202, status='in_progress')
        db.session.add(lesson)
        db.session.commit()
        monkeypatch.delenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', raising=False)
        assert not queue_student_lesson_started(lesson, 104)
        monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
        monkeypatch.setenv('ENVIRONMENT', 'sandbox')
        assert not queue_student_lesson_started(lesson, 104)
        assert UserNotification.query.filter_by(user_id=102, kind='lesson_started_student').count() == 0


def test_concurrent_teacher_starts_create_one_notification(app, family, session_redis, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.models import Lesson, TelegramDelivery, UserNotification
    from app.telegram.lesson_events import queue_student_lesson_started

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Row-lock concurrency requires isolated PostgreSQL')
        lesson = Lesson(teacher_id=104, student_id=202, status='in_progress', started_at=datetime.now(timezone.utc))
        db.session.add(lesson)
        db.session.commit()
        lesson_id = lesson.lesson_id
    barrier = Barrier(4)
    def enqueue(_):
        with app.app_context():
            row = db.session.get(Lesson, lesson_id)
            barrier.wait(timeout=10)
            return queue_student_lesson_started(row, 104)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert sum(pool.map(enqueue, range(4))) == 1
    with app.app_context():
        assert UserNotification.query.filter_by(user_id=102, kind='lesson_started_student').count() == 1
        assert TelegramDelivery.query.filter_by(user_id=102, kind='lesson_started_student').count() == 1


def test_sandbox_digests_exclude_foreign_records_and_revalidate_before_delivery(app, family, monkeypatch):
    from zoneinfo import ZoneInfo
    from app.models import Lesson, PlatformBugReport, Tasks, TelegramDelivery
    from app.telegram.digests import build_digest, digest_allowed, produce_digests, set_preference

    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        zone = ZoneInfo('Europe/Moscow')
        for uid, suffix in ((102, 'student'), (104, 'teacher')):
            user = db.session.get(User, uid)
            user.is_qa_pool = True
            user.username = 'oristera-telegram-qa-test-' + suffix
        admin = User(id=106, username='oristera-telegram-qa-test-admin', role='admin',
                     is_active=True, is_qa_pool=True)
        db.session.add(admin)
        db.session.add(UserProfile(user_id=106, telegram_chat_id=10106, telegram_notifications_enabled=True,
                                   timezone='Europe/Moscow'))
        foreign_report = PlatformBugReport(user_id=103, description='Foreign report', status='new')
        qa_report = PlatformBugReport(user_id=102, description='QA report', status='new')
        foreign_task = Tasks(task_number=1, content_html='Foreign task', created_by_id=105, is_active=True)
        qa_task = Tasks(task_number=2, content_html='QA task', created_by_id=104, is_active=True)
        foreign_work = Assignment(title='Foreign work', assignment_type='homework', created_by_id=105,
                                  deadline=now + timedelta(hours=1))
        qa_work = Assignment(title='QA work', assignment_type='homework', created_by_id=104,
                             deadline=now + timedelta(hours=2))
        db.session.add_all([foreign_report, qa_report, foreign_task, qa_task, foreign_work, qa_work])
        db.session.flush()
        db.session.add_all([
            Submission(assignment_id=foreign_work.assignment_id, student_id=202, status='ASSIGNED'),
            Submission(assignment_id=qa_work.assignment_id, student_id=202, status='ASSIGNED'),
            Lesson(student_id=202, teacher_id=105, topic='Foreign lesson', status='planned',
                   lesson_date=now + timedelta(hours=1)),
            Lesson(student_id=202, teacher_id=104, topic='QA lesson', status='planned',
                   lesson_date=now + timedelta(hours=2)),
        ])
        db.session.commit()
        day = now.astimezone(zone).date()
        student = build_digest(db.session.get(User, 102), 'student', 'morning', day)
        assert 'Foreign' not in student['text'] and 'QA lesson' in student['text']
        assert 'Активных работ: 1' in student['text'] and student['target_ids']['assignment_id'] == qa_work.assignment_id
        digest = build_digest(admin, 'admin', 'morning', day)
        assert 'Открытых обращений: 1' in digest['text'] and 'Задач на модерации: 1' in digest['text']
        assert digest['target_ids'] == {'item_id': qa_report.id}
        wall = now.astimezone(zone).strftime('%H:%M')
        set_preference(admin, 'admin', {'period': 'morning', 'time': wall, 'weekday': 0, 'enabled': True})
        assert produce_digests(now) == 1
        delivery = TelegramDelivery.query.filter_by(user_id=106, kind='workspace_digest').one()
        meta = delivery.payload['meta']
        assert digest_allowed(106, meta)
        qa_report.user_id = 103
        db.session.commit()
        assert not digest_allowed(106, meta)
        qa_report.user_id = 102
        qa_task.created_by_id = 105
        db.session.commit()
        assert not digest_allowed(106, meta)
        qa_task.created_by_id = 104
        db.session.commit()
        assert digest_allowed(106, meta)
        admin.is_qa_pool = False
        db.session.commit()
        assert not digest_allowed(106, meta)
        with pytest.raises(ValueError, match='invalid_context'):
            build_digest(admin, 'admin', 'morning', day)
        monkeypatch.setenv('ENVIRONMENT', 'local')
        assert not digest_allowed(106, meta)


def test_bot_workspace_tokens_are_role_bound_and_recheck_objects(app, family, session_redis, monkeypatch):
    import asyncio
    from app.telegram.v3 import navigation
    from app.telegram.v3.screens import workspace as bot
    from app.telegram.workspace import WorkspaceError
    captured = []
    async def render(update, text, markup):
        captured.append((text, markup))
    monkeypatch.setattr(bot, 'render_screen', render)
    monkeypatch.setattr(bot, 'get_mini_app_url', lambda: 'https://example.test/tg-app')
    with app.app_context():
        student = db.session.get(User, 102)
        other = db.session.get(User, 103)
        asyncio.run(bot.show_list(None, student, 'student', 'homework'))
        item = captured[-1][1].inline_keyboard[0][0].callback_data.rsplit(':', 1)[1]
        with pytest.raises(WorkspaceError):
            bot._get(other, 'student', item)
        asyncio.run(bot.show_item(None, student, 'student', item))
        assert 'First' in captured[-1][0]
        db.session.get(Student, 202).is_active = False
        db.session.commit()
        with pytest.raises(WorkspaceError):
            asyncio.run(bot.show_item(None, student, 'student', item))
        assert navigation.read_route('v3:work:item:' + item)
        assert not navigation.read_route('v3:work:do:' + item)


def test_admin_support_and_moderation_require_permissions_confirmation_and_audit(app, family, session_redis):
    from app.models import AuditLog, PlatformBugReport, TaskReview, Tasks
    with app.app_context():
        admin = User(id=106, username='qa-admin', role='admin', is_active=True)
        db.session.add(admin); db.session.flush()
        db.session.add(UserProfile(user_id=106, telegram_chat_id=10106))
        report = PlatformBugReport(user_id=102, description='QA support', status='new')
        task = Tasks(task_number=7, content_html='QA content', ingest_status='ready', is_active=True)
        db.session.add_all([report, task]); db.session.commit()
        rid, tid = report.id, task.task_id
    db.session.expire_all()
    with app.test_client() as client:
        def auth(uid):
            token = client.post('/tg-app/api/session', json={'init_data': init_data(10000+uid)}).json['token']
            return {'Authorization': 'Bearer ' + token}
        admin, teacher = auth(106), auth(104)
        def read(headers, role, section, **extra):
            return client.post('/tg-app/api/workspace', headers=headers,
                               json={'context': role, 'section': section, **extra})
        def command(headers, role, action, data):
            return client.post('/tg-app/api/workspace/command', headers=headers,
                               json={'context': role, 'action': action, 'data': data})
        assert read(teacher, 'teacher', 'problems').status_code == 403
        assert read(admin, 'admin', 'problems').json['items'][0]['id'] == rid
        assert read(admin, 'admin', 'operation_detail', kind='problems', id=rid).json['can_manage']
        support = {'id': rid, 'status': 'in_progress', 'expected_status': 'new', 'reason': 'Investigating',
                   'confirmed': True, 'idempotency_key': 'qa-support-command-123456'}
        assert command(teacher, 'teacher', 'support.status', support).status_code == 403
        assert command(admin, 'admin', 'support.status', {**support, 'confirmed': False}).status_code == 400
        assert command(admin, 'admin', 'support.status', support).status_code == 200
        assert command(admin, 'admin', 'support.status', support).json['replay']
        review = {'id': tid, 'status': 'ok', 'expected_status': 'new', 'notes': 'QA checked',
                  'confirmed': True, 'idempotency_key': 'qa-moderation-command-123456'}
        assert command(admin, 'admin', 'moderation.review', review).status_code == 200
        with app.app_context():
            assert db.session.get(PlatformBugReport, rid).status == 'in_progress'
            assert TaskReview.query.filter_by(task_id=tid).one().status == 'ok'
            assert AuditLog.query.filter_by(action='support_ticket_updated', user_id=106).count() == 1


def test_parent_cannot_read_private_notes_and_task_files_require_visible_work(app, family, session_redis, tmp_path):
    from app.models import AssignmentTask, Tasks
    with app.app_context():
        student = db.session.get(Student, 202)
        student.mentor_id, student.notes = 104, 'Private teacher note'
        sub = db.session.get(Submission, family['submission'])
        sub.status = 'ASSIGNED'
        sub.results_published_at = datetime.now(timezone.utc)
        sub.teacher_feedback = 'Private feedback'
        assignment = db.session.get(Assignment, family['assignment'])
        assignment.hide_before_start = True
        task = Tasks(task_number=1, content_html='QA task', ingest_status='ready',
                     attached_files=json.dumps([{'path': '/attachments/task/1/example.txt', 'name': 'Example.txt'}]))
        db.session.add(task); db.session.flush()
        link = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, max_score=1)
        db.session.add(link); db.session.commit()
        task_id, link_id = task.task_id, link.assignment_task_id
    folder = tmp_path / str(task_id); folder.mkdir()
    (folder / 'example.txt').write_text('QA attachment')
    app.config['TASK_ATTACHMENTS_ROOT'] = str(tmp_path)
    db.session.expire_all()
    with app.test_client() as client:
        def auth(uid):
            token = client.post('/tg-app/api/session', json={'init_data': init_data(10000+uid)}).json['token']
            return {'Authorization': 'Bearer ' + token}
        parent, student, teacher = auth(101), auth(102), auth(104)
        def read(headers, context, section, **extra):
            return client.post('/tg-app/api/workspace', headers=headers,
                               json={'context': context, 'section': section, **extra})
        sid = family['submission']
        detail = read(parent, 'parent', 'work_detail', assignment_id=family['assignment'],
                      submission_id=sid, student_id=202).json
        assert detail['feedback'] is None and not detail['description']
        def download(headers, context):
            return client.post(f'/tg-app/api/workspace/work/{sid}/task-file', headers=headers,
                               json={'context': context, 'task_id': link_id, 'index': 0})
        assert download(student, 'student').status_code == 404
        assert download(parent, 'parent').status_code == 403
        assert download(teacher, 'teacher').data == b'QA attachment'
        assert read(teacher, 'teacher', 'entity_detail', kind='students', id=202).json['private_notes'] == 'Private teacher note'
        assert read(parent, 'parent', 'entity_detail', kind='students', id=202).status_code == 403
        version = read(student, 'student', 'work_detail', assignment_id=family['assignment'], submission_id=sid).json['version']
        assert client.post('/tg-app/api/workspace/command', headers=student, json={
            'context':'student','action':'work.start','data':{'id':sid,'version':version}}).status_code == 200
        assert download(student, 'student').data == b'QA attachment'


def test_sandbox_materials_never_expose_non_qa_library_files(app, family, session_redis, tmp_path, monkeypatch):
    from app.models import LibraryMaterial

    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_SESSION_NAMESPACE', 'material-test')
    monkeypatch.setattr(app, 'root_path', str(tmp_path))
    directory = tmp_path / 'static' / 'uploads' / 'library'
    directory.mkdir(parents=True)
    with app.app_context():
        for uid, suffix in ((102, 'student'), (104, 'teacher')):
            user = db.session.get(User, uid)
            user.is_qa_pool = True
            user.username = 'oristera-telegram-qa-' + suffix
        materials = []
        for name, teacher in (('qa', 104), ('foreign', 105)):
            (directory / (name + '.txt')).write_text(name)
            material = LibraryMaterial(title=name, filename=name + '.txt', original_filename=name + '.txt',
                                       file_path=name + '.txt', teacher_id=teacher, is_visible_to_students=True)
            db.session.add(material)
            materials.append(material)
        db.session.commit()
        qa_id, foreign_id = (m.id for m in materials)
    with app.test_client() as client:
        for uid, role in ((102, 'student'), (104, 'teacher')):
            token = client.post('/tg-app/api/session', json={'init_data': init_data(10000 + uid)}).json['token']
            headers = {'Authorization': 'Bearer ' + token}
            result = client.post('/tg-app/api/workspace', headers=headers, json={'context': role, 'section': 'materials'})
            assert [item['id'] for item in result.json['items']] == [qa_id]
            def detail(identity):
                return client.post('/tg-app/api/workspace', headers=headers,
                                   json={'context': role, 'section': 'material_detail', 'id': identity})
            assert detail(qa_id).json['title'] == 'qa'
            assert detail(foreign_id).status_code == 404
            def download(identity):
                return client.post(f'/tg-app/api/workspace/material/{identity}', headers=headers, json={'context': role})
            assert download(qa_id).data == b'qa'
            assert download(foreign_id).status_code == 404
            if role == 'student':
                student_headers = headers
        monkeypatch.setenv('ENVIRONMENT', 'local')
        result = client.post('/tg-app/api/workspace', headers=student_headers,
                             json={'context': 'student', 'section': 'materials'})
        assert {item['id'] for item in result.json['items']} == {qa_id, foreign_id}


def test_lesson_files_require_current_schedule_access(app, family, session_redis, tmp_path):
    from app.models import Lesson
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        lesson = Lesson(student_id=202, teacher_id=104, topic='QA lesson', status='planned',
                        lesson_date=datetime.now(timezone.utc), materials=[
                            {'name': 'Notes.txt', 'storage_path': 'lessons/1/notes.txt'},
                            {'name': 'Outside', 'storage_path': 'lessons/1/escape.txt'}])
        db.session.add(lesson); db.session.commit()
        lid = lesson.lesson_id
    folder = tmp_path / str(lid); folder.mkdir()
    (folder / 'notes.txt').write_text('QA lesson material')
    (tmp_path / 'outside.txt').write_text('private')
    (folder / 'escape.txt').symlink_to(tmp_path / 'outside.txt')
    app.config['LESSON_UPLOAD_ROOT'] = str(tmp_path)
    with app.test_client() as client:
        def auth(uid):
            token = client.post('/tg-app/api/session', json={'init_data': init_data(10000+uid)}).json['token']
            return {'Authorization': 'Bearer ' + token}
        student, teacher, parent, other = (auth(uid) for uid in (102, 104, 101, 103))
        def download(headers, context, key='m:0'):
            return client.post(f'/tg-app/api/workspace/lesson/{lid}/file', headers=headers,
                               json={'context': context, 'id': key})
        assert download(student, 'student').data == b'QA lesson material'
        assert download(teacher, 'teacher').data == b'QA lesson material'
        assert download(parent, 'parent').status_code == 403
        assert download(other, 'student').status_code == 404
        assert download(student, 'student', 'm:1').status_code == 404
        assert download(student, 'student', '../../outside.txt').status_code == 404


def test_parent_notifications_respect_access_and_hide_private_comments(app, family, session_redis):
    from app.models import TelegramDelivery, UserNotification
    from app.notifications.service import notify_student_and_parents
    from app.telegram.delivery import validate_delivery_freshness
    with app.app_context():
        student = db.session.get(Student, 202)
        notify_student_and_parents(student, kind='assignment_graded', title='Работа проверена',
                                   body='Private comment', meta={'assignment_id': family['assignment'],
                                   'submission_id': family['submission'], 'teacher_comment': 'Private comment'})
        db.session.commit()
        parent = UserNotification.query.filter_by(user_id=101).one()
        assert parent.body is None and 'teacher_comment' not in parent.meta and parent.meta['family_safe']
        assert UserNotification.query.filter_by(user_id=102).one().body == 'Private comment'
        delivery = TelegramDelivery.query.filter_by(user_id=101).one()
        assert 'Private comment' not in str(delivery.payload)
        assert validate_delivery_freshness(delivery)[0]
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'access_level': 'schedule_only'})
        db.session.commit()
        assert validate_delivery_freshness(delivery) == (False, 'family_scope_changed')
        notify_student_and_parents(db.session.get(Student, 203), kind='assignment_graded', title='Private', body='secret')
        db.session.commit()
        assert UserNotification.query.filter_by(user_id=101).count() == 1


def test_notification_links_open_only_the_recipient_work(app, family, session_redis, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from app.models import TelegramDelivery
    from app.notifications.service import notify_user
    from app.telegram.notification_templates import _workspace_button

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_MINI_APP_URL', 'https://boostudy.ru/tg-app')
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        db.session.commit()
        aid, sid = family['assignment'], family['submission']
        notify_user(102, kind='assignment_assigned', title='Новое задание',
                    meta={'assignment_id': aid, 'recipient_role': 'student'})
        notify_user(104, kind='teacher_homework_submitted', title='Работа сдана',
                    meta={'submission_id': sid, 'recipient_role': 'teacher', 'student_id': 202})
        notify_user(101, kind='assignment_graded', title='Работа проверена',
                    meta={'assignment_id': aid, 'submission_id': sid, 'student_user_id': 102,
                          'recipient_role': 'parent'})
        db.session.commit()
        for uid, role, section in [(102, 'student', 'homework'), (104, 'teacher', 'review'),
                                   (101, 'parent', 'homework')]:
            delivery = TelegramDelivery.query.filter_by(user_id=uid).one()
            url = delivery.payload['reply_markup']['inline_keyboard'][0][0]['web_app']['url']
            query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
            assert query['context'] == role and query['section'] == section
            assert query['assignment_id'] == str(aid) and query['submission_id'] == str(sid)
            assert query['student_id'] == '202'
            if role == 'parent':
                assert query['child_id'] == '202'
            with app.test_client() as client:
                token = client.post('/tg-app/api/session', json={'init_data': init_data(10000 + uid)}).json['token']
                headers = {'Authorization': 'Bearer ' + token}
                response = client.post('/tg-app/api/workspace', headers=headers,
                                       json={'context': role, 'section': 'work_detail', 'assignment_id': aid,
                                             'submission_id': sid, 'student_id': 202})
                assert response.status_code == 200 and response.json['id'] == sid
                inbox = client.post('/tg-app/api/workspace', headers=headers,
                                    json={'context': role, 'section': 'notifications'})
                assert delivery.notification_id in {entry['id'] for entry in inbox.json['items']}
                detail_response = client.post('/tg-app/api/workspace', headers=headers,
                    json={'context': role, 'section': 'notification_detail', 'id': delivery.notification_id})
                assert detail_response.status_code == 200
                assert detail_response.json['target']['submission_id'] == sid
                assert detail_response.json['target']['section'] == section
                if role == 'parent':
                    parent_headers, parent_notification = headers, delivery.notification_id

        assert _workspace_button(105, 'teacher', 'teacher_homework_submitted',
                                 {'assignment_id': aid, 'submission_id': sid}) is None
        assert _workspace_button(103, 'student', 'assignment_assigned', {'assignment_id': aid}) is None
        assert _workspace_button(101, 'parent', 'assignment_graded',
                                 {'assignment_id': family['other'], 'submission_id': family['foreign'],
                                  'student_id': 203}) is None
        assert _workspace_button(102, 'student', 'assignment_assigned',
                                 {'assignment_id': aid, 'submission_id': 'invalid'}) is None
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'is_confirmed': False})
        db.session.commit()
        assert _workspace_button(101, 'parent', 'assignment_graded',
                                 {'assignment_id': aid, 'submission_id': sid}) is None
        with app.test_client() as client:
            response = client.post('/tg-app/api/workspace', headers=parent_headers,
                json={'context': 'parent', 'section': 'notification_detail', 'id': parent_notification})
            assert response.status_code == 404
            response = client.post('/tg-app/api/workspace/command', headers=parent_headers,
                json={'context': 'parent', 'action': 'notification.read', 'data': {'id': parent_notification}})
            assert response.status_code == 404


def test_finance_history_uses_recorded_deductions_and_scoped_plans(app, family, session_redis, monkeypatch):
    from zoneinfo import ZoneInfo
    from app.models import AuditLog, Lesson, TariffPlan, UserNotification, UserSubscription

    now = datetime.now(timezone.utc)
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        FamilyTie.query.filter_by(parent_id=101, student_id=103).update({'access_level': 'financial_only'})
        lessons = [
            Lesson(student_id=202, teacher_id=104, topic='Own completed', lesson_date=now-timedelta(days=2),
                   status='completed', balance_deducted=True, duration=90),
            Lesson(student_id=202, teacher_id=105, topic='Other teacher', lesson_date=now-timedelta(days=1),
                   status='completed', balance_deducted=True, duration=60),
            Lesson(student_id=202, teacher_id=104, topic='Upcoming', lesson_date=now+timedelta(days=2),
                   status='planned', balance_deducted=False, duration=90),
            Lesson(student_id=202, teacher_id=105, topic='Other upcoming', lesson_date=now+timedelta(days=3),
                   status='planned', balance_deducted=False, duration=60),
            Lesson(student_id=202, teacher_id=104, topic='Free', lesson_type='free',
                   lesson_date=now+timedelta(days=4), status='planned', balance_deducted=False),
            Lesson(student_id=202, teacher_id=104, topic='Old lesson', lesson_date=now-timedelta(days=31),
                   status='completed', balance_deducted=True),
            Lesson(student_id=203, teacher_id=105, topic='Private topic', lesson_date=now-timedelta(days=3),
                   status='completed', balance_deducted=True),
        ]
        db.session.add_all(lessons)
        db.session.flush()
        db.session.add(AuditLog(action='lesson.balance_deducted', entity='Lesson', entity_id=lessons[0].lesson_id,
                                status='success', meta_data=json.dumps({'units': 2})))
        plan = TariffPlan(title='QA plan')
        db.session.add(plan); db.session.flush()
        db.session.add(UserSubscription(user_id=103, plan_id=plan.plan_id, status='active',
                                        started_at=now.replace(tzinfo=None), lessons_remaining=4,
                                        note='Private note'))
        local_now = now.astimezone(ZoneInfo('Europe/Moscow')).replace(tzinfo=None)
        db.session.add_all([
            UserNotification(user_id=103, kind='lesson_balance_changed', title='Private title', created_at=local_now,
                meta={'student_user_id': 103, 'recipient_role': 'student', 'delta': '+3',
                      'lessons_remaining': 7, 'reason': 'Private reason'}),
            UserNotification(user_id=103, kind='lesson_balance_changed', title='Unrelated', created_at=local_now,
                meta={'student_user_id': 102, 'recipient_role': 'parent', 'delta': '+9', 'lessons_remaining': 99}),
        ])
        foreign_lesson_id = lessons[-1].lesson_id
        db.session.commit()
    with app.test_client() as client:
        headers = {}
        for uid in (101, 102, 103, 104):
            token = client.post('/tg-app/api/session', json={'init_data': init_data(10000+uid)}).json['token']
            headers[uid] = {'Authorization': 'Bearer ' + token}
        def view(uid, role, section, **data):
            return client.post('/tg-app/api/workspace', headers=headers[uid],
                               json={'context': role, 'section': section, **data})
        teacher = view(104, 'teacher', 'entity_detail', kind='finance', id=202)
        assert teacher.json['finance']['deducted_lessons'] == 1
        assert teacher.json['finance']['estimated_units'] == 2
        teacher_history = view(104, 'teacher', 'finance_history', student_id=202, kind='lessons').json
        assert [(r['title'], r['units']) for r in teacher_history['items']] == [('Own completed', 2)]
        assert view(104, 'teacher', 'finance_history', student_id=202, kind='subscriptions').status_code == 403
        student = view(102, 'student', 'finance_history', student_id=202, kind='upcoming').json
        assert [(r['title'], r['units']) for r in student['items']] == [('Upcoming', 2), ('Other upcoming', 1)]
        history = view(102, 'student', 'finance_history', student_id=202, kind='lessons').json
        assert [(r['title'], r['units']) for r in history['items']] == [('Other teacher', None), ('Own completed', 2)]
        all_history = view(102, 'student', 'finance_history', student_id=202, kind='lessons', days='all').json
        assert [r['title'] for r in all_history['items']] == ['Other teacher', 'Own completed', 'Old lesson']
        assert view(102, 'student', 'finance_history', student_id=203).status_code == 404
        assert view(101, 'parent', 'entity_detail', kind='schedule', id=foreign_lesson_id).status_code == 404
        private = view(101, 'parent', 'finance_history', student_id=203, kind='lessons').json
        assert private['items'][0]['title'] == 'Занятие' and 'Private topic' not in str(private)
        subscriptions = view(101, 'parent', 'finance_history', student_id=203, kind='subscriptions').json
        assert subscriptions['items'][0]['title'] == 'QA plan' and 'Private note' not in str(subscriptions)
        changes = view(101, 'parent', 'finance_history', student_id=203, kind='changes').json
        assert len(changes['items']) == 1 and changes['items'][0]['delta'] == '+3'
        assert changes['items'][0]['remaining'] == 7 and 'Private' not in str(changes)
        assert view(104, 'teacher', 'finance_history', student_id=202, kind='changes').status_code == 403
        assert view(102, 'student', 'finance_history', student_id=203, kind='changes').status_code == 404
        assert view(101, 'parent', 'finance_history', student_id=203, days=8).status_code == 400
        assert view(101, 'parent', 'finance_history', student_id=203, kind=[]).status_code == 400
    import asyncio
    from app.telegram.v3.screens.workspace import _put, handle
    render = AsyncMock()
    monkeypatch.setattr('app.telegram.v3.screens.workspace.render_screen', render)
    with app.app_context():
        parent = db.session.get(User, 101)
        origin = _put(parent, 'parent', {'section': 'finance', 'page': 1, 'search': '', 'period': 'week',
                                         'item_id': 203, 'submission_id': None})
        token = _put(parent, 'parent', {'student_id': 203, 'kind': 'lessons', 'page': 1, 'days': 30, 'origin': origin})
        asyncio.run(handle(None, parent, 'parent', 'finance', [token]))
        assert 'Занятие' in render.await_args.args[1] and 'Private topic' not in render.await_args.args[1]


def test_balance_notifications_respect_family_financial_access(app, family, session_redis):
    from app.models import UserNotification, TelegramDelivery
    from app.telegram.notifications import notify_lesson_balance_changed
    with app.app_context():
        assert notify_lesson_balance_changed(student_user_id=102, before=3, after=2, reason='Private reason')
        notice = UserNotification.query.filter_by(user_id=101, kind='lesson_balance_changed').one()
        assert notice.body is None and 'reason' not in notice.meta
        assert notice.meta['lessons_remaining'] == 2 and notice.meta['delta'] == '-1'
        assert 'Private reason' not in str(TelegramDelivery.query.filter_by(user_id=101).all())
        assert notify_lesson_balance_changed(student_user_id=103, before=3, after=2)
        assert UserNotification.query.filter_by(user_id=101, kind='lesson_balance_changed').count() == 1


def test_notification_targets_recheck_lesson_and_financial_scope(app, family, session_redis, monkeypatch):
    from app.models import Lesson
    from app.telegram.notification_templates import workspace_notification_target as target
    from app.telegram.notifications import notify_lesson_balance_changed

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('ENVIRONMENT', 'local')
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        lesson = Lesson(student_id=202, teacher_id=104, status='planned', topic='QA')
        db.session.add(lesson); db.session.commit()
        meta = {'lesson_id': lesson.lesson_id, 'student_id': 202, 'student_user_id': 102, 'family_safe': True}
        for uid, role in [(102, 'student'), (104, 'teacher'), (101, 'parent')]:
            expected = {'context': role, 'section': 'schedule', 'item_id': lesson.lesson_id}
            if role == 'parent': expected['child_id'] = 202
            assert target(uid, role, 'lesson_material_added', meta) == expected
        assert target(103, 'student', 'lesson_material_added', meta) is None
        assert target(105, 'teacher', 'lesson_material_added', meta) is None
        assert target(102, 'student', 'lesson_material_added', {**meta, 'student_id': 203}) is None
        assert notify_lesson_balance_changed(student_user_id=102, before=3, after=2)
        from app.models import UserNotification
        for uid, role in [(102, 'student'), (101, 'parent')]:
            notice = UserNotification.query.filter_by(user_id=uid, kind='lesson_balance_changed').one()
            expected = {'context': role, 'section': 'finance', 'item_id': 202}
            if role == 'parent': expected['child_id'] = 202
            assert target(uid, role, notice.kind, notice.meta) == expected
        assert target(101, 'parent', 'lesson_balance_changed', {'student_user_id': 103}) is None
        assert target(102, 'student', 'lesson_balance_changed', {'student_user_id': 103}) is None
        lesson.teacher_id = 105
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'access_level': 'schedule_only'})
        db.session.commit()
        assert target(104, 'teacher', 'lesson_material_added', meta) is None
        assert target(101, 'parent', 'lesson_balance_changed', {'student_user_id': 102}) is None
        assert target(101, 'parent', 'lesson_material_added', meta) is None
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'is_confirmed': False})
        db.session.commit()
        assert target(101, 'parent', 'lesson_material_added', meta) is None


def test_queued_lesson_and_balance_notifications_recheck_recipient_scope(app, family, session_redis):
    from app.models import Lesson
    from app.telegram.delivery import enqueue_delivery, validate_delivery_freshness

    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        lesson = Lesson(student_id=202, teacher_id=104, status='planned', topic='QA')
        db.session.add(lesson); db.session.flush()
        meta = {'lesson_id': lesson.lesson_id, 'student_id': 202, 'student_user_id': 102}
        rows = [enqueue_delivery(uid, 'QA', kind='lesson_material_added',
                    meta={**meta, 'recipient_role': role, 'family_safe': role == 'parent'},
                    lesson_id=lesson.lesson_id, dedupe_key=f'qa:material:{uid}')
                for uid, role in [(102, 'student'), (104, 'teacher'), (101, 'parent')]]
        balance = enqueue_delivery(102, 'QA', kind='lesson_balance_changed',
                                   meta={'recipient_role': 'student', 'student_user_id': 102},
                                   dedupe_key='qa:balance:102')
        db.session.commit()
        assert all(validate_delivery_freshness(row) == (True, None) for row in [*rows, balance])
        lesson.student_id, lesson.teacher_id = 203, 105
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'access_level': 'schedule_only'})
        db.session.get(User, 102).is_active = False
        db.session.commit()
        assert validate_delivery_freshness(rows[0]) == (False, 'lesson_scope_changed')
        assert validate_delivery_freshness(rows[1]) == (False, 'lesson_scope_changed')
        assert validate_delivery_freshness(rows[2]) == (False, 'family_scope_changed')
        assert validate_delivery_freshness(balance) == (False, 'balance_scope_changed')


def test_lesson_upload_notifies_scoped_family_without_private_reason(app, family, session_redis, tmp_path, monkeypatch):
    import io
    from app.models import Lesson, UserNotification
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        lesson = Lesson(student_id=202, teacher_id=104, topic='QA material', status='planned')
        db.session.add(lesson); db.session.commit()
        lid = lesson.lesson_id
    app.config['LESSON_UPLOAD_ROOT'] = str(tmp_path / 'lessons')
    monkeypatch.setattr('app.lessons.lesson_socket.emit_lesson_material_added', lambda *args: None)
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['_user_id'], session['_fresh'], session['sandbox_role'] = '104', True, 'teacher'
        response = client.post(f'/lesson/{lid}/upload', data={'file': (io.BytesIO(b'QA'), 'plan.txt')})
        assert response.status_code == 200, response.json
    with app.app_context():
        assert UserNotification.query.filter_by(user_id=102, kind='lesson_material_added').count() == 1
        parent = UserNotification.query.filter_by(user_id=101, kind='lesson_material_added').one()
        assert parent.body is None and parent.meta['lesson_id'] == lid and parent.meta['family_safe']


def test_progress_metrics_and_teacher_home_use_scoped_published_records(app, family, session_redis):
    from app.telegram.application import build_today_view
    from app.telegram.workspace import workspace_read
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        sub = db.session.get(Submission, family['submission'])
        sub.results_published_at = datetime.now(timezone.utc)
        foreign = db.session.get(Assignment, family['other'])
        foreign.deadline = datetime.now(timezone.utc) - timedelta(days=1)
        db.session.add(Submission(assignment_id=foreign.assignment_id, student_id=202, status='ASSIGNED'))
        db.session.commit()
        teacher = db.session.get(User, 104)
        home = build_today_view(teacher, 'teacher', all_children=True)
        assert home.overdue_count == 0 and not home.urgent_assignments
        parent = db.session.get(User, 101)
        summary = workspace_read(parent, 'parent', 'progress', {})['summary']
        assert summary['weeks'][-1]['average'] == 80 and 'experience' not in summary
        creator = User(id=107, username='qa-creator', role='creator', is_active=True)
        db.session.add(creator); db.session.commit()
        metrics = workspace_read(creator, 'creator', 'metrics', {})['metrics']
        assert metrics['active_students'] == 2 and metrics['current']['registrations'] >= 0
        detail = workspace_read(creator, 'creator', 'metrics_detail', {'metric':'registrations','days':30})
        assert detail['days']


def test_learning_topics_and_teacher_trends_use_scoped_platform_evidence(app, family):
    from app.models import ExamSkill, Lesson, LessonOutcome, StudentSkill
    from app.telegram.digests import build_digest
    from app.telegram.workspace import WorkspaceError, workspace_read

    with app.app_context():
        now = datetime.now(timezone.utc)
        db.session.get(Student, 202).mentor_id = 104
        skills = [ExamSkill(title=title, topic='Алгебра')
                  for title in ('Уравнения', 'Дроби', 'Геометрия', 'Не проверено')]
        db.session.add_all(skills)
        db.session.flush()
        db.session.add_all([
            StudentSkill(student_id=202, skill_id=skills[0].skill_id, mastery_percent=90, state='mastered',
                         last_checked_at=now, next_review_at=now - timedelta(days=1)),
            StudentSkill(student_id=202, skill_id=skills[1].skill_id, mastery_percent=40, state='learning',
                         last_checked_at=now),
            StudentSkill(student_id=203, skill_id=skills[2].skill_id, mastery_percent=20, state='learning',
                         last_checked_at=now),
            StudentSkill(student_id=202, skill_id=skills[3].skill_id, mastery_percent=0, state='not_started'),
        ])
        lesson = Lesson(student_id=202, teacher_id=104, topic='Алгебра', status='completed',
                        lesson_date=now - timedelta(days=2))
        db.session.add(lesson)
        db.session.flush()
        db.session.add(LessonOutcome(lesson_id=lesson.lesson_id, covered=['Дроби'], teacher_note='Private'))
        sub = db.session.get(Submission, family['submission'])
        sub.results_published_at = now - timedelta(days=1)
        foreign = db.session.get(Assignment, family['other'])
        db.session.add(Submission(assignment_id=foreign.assignment_id, student_id=202, status='GRADED',
                                  percentage=10, results_published_at=now - timedelta(days=1)))
        db.session.commit()

        parent, teacher = db.session.get(User, 101), db.session.get(User, 104)
        summary = workspace_read(parent, 'parent', 'progress', {})['summary']
        assert [x['title'] for x in summary['topics']['mastered']] == ['Уравнения']
        assert [x['title'] for x in summary['topics']['weak']] == ['Дроби']
        assert [(x['title'], x['reason']) for x in summary['topics']['recommendations']] == [
            ('Уравнения', 'scheduled'), ('Дроби', 'weak')]
        assert [x['title'] for x in summary['topics']['covered']] == ['Дроби']
        assert all(hidden not in str(summary) for hidden in ('Private', 'Геометрия', 'Не проверено'))
        with pytest.raises(WorkspaceError):
            workspace_read(parent, 'parent', 'progress', {'child_id': 203})
        detail = workspace_read(teacher, 'teacher', 'entity_detail', {'kind': 'students', 'id': 202})
        assert detail['progress']['weeks'][-1]['average'] == 80
        assert 'topics' not in detail['progress']
        digest = build_digest(db.session.get(User, 102), 'student', 'weekly', now.date())
        assert 'Навык для повторения: Уравнения' in digest['text']
        assert 'Геометрия' not in digest['text']


def test_postgresql_expand_migrations_and_concurrent_receipts(app, family):
    import importlib.util
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import inspect
    from app.models import AuditLog
    from app.telegram.command_store import execute_once

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Requires an isolated PostgreSQL test database')
        root = Path(__file__).resolve().parents[2] / 'migrations' / 'versions'
        modules = []
        for name in ('telegram_command_receipts_20261218', 'telegram_digest_preferences_20261218'):
            spec = importlib.util.spec_from_file_location(name, root / (name + '.py'))
            module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
            modules.append(module)
        with db.engine.begin() as connection:
            with Operations.context(MigrationContext.configure(connection)):
                # This fixture is an isolated, freshly created test database.
                for module in reversed(modules):
                    module.downgrade()
                for module in modules:
                    module.upgrade()
            tables = inspect(connection)
            assert tables.has_table('telegram_command_receipts')
            assert tables.has_table('telegram_digest_preferences')
            assert tables.get_unique_constraints('telegram_command_receipts')
            assert tables.get_indexes('telegram_digest_preferences')
        db.session.get(Student, 202).lessons_balance = 10
        db.session.commit()

    barrier = threading.Barrier(2)
    data = {'confirmed': True, 'idempotency_key': 'qa-concurrent-receipt-123456'}
    def run():
        with app.app_context():
            user = db.session.get(User, 104)
            barrier.wait(timeout=10)
            def mutate():
                student = db.session.get(Student, 202)
                time.sleep(.1)
                student.lessons_balance += 1
                return {'id': student.student_id}
            return execute_once(user, 'teacher', 'test.command', data, mutate)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert sorted(r['replay'] for r in results) == [False, True]
    with app.app_context():
        assert db.session.get(Student, 202).lessons_balance == 11
        assert AuditLog.query.filter_by(action='telegram_test_command').count() == 1


def test_postgresql_bounded_workspace_read_load(app, family, session_redis, record_property):
    from concurrent.futures import ThreadPoolExecutor
    from http.client import HTTPConnection
    from threading import Thread
    from time import perf_counter
    from werkzeug.serving import WSGIRequestHandler, make_server

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Requires an isolated PostgreSQL test database')
        for uid, role in [(106, 'admin'), (107, 'creator')]:
            db.session.add(User(id=uid, username=f'qa-{uid}', role=role, is_active=True))
            db.session.flush()
            db.session.add(UserProfile(user_id=uid, telegram_chat_id=10000 + uid))
        db.session.commit()
    roles = [(101, 'parent', 'children'), (102, 'student', 'homework'), (104, 'teacher', 'schedule'),
             (106, 'admin', 'problems'), (107, 'creator', 'metrics')]
    with app.test_client() as client:
        tokens = [(role, section, client.post('/tg-app/api/session',
                   json={'init_data': init_data(10000 + uid)}).json['token']) for uid, role, section in roles]

    class QuietHandler(WSGIRequestHandler):
        def log_request(self, code='-', size='-'):
            if not str(code).startswith('2'):
                super().log_request(code, size)

    server = make_server('127.0.0.1', 0, app, threaded=True, request_handler=QuietHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def read(request):
        role, section, token = request
        start = perf_counter()
        connection = HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        try:
            connection.request('POST', '/tg-app/api/workspace',
                body=json.dumps({'context': role, 'section': section}),
                headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'})
            response = connection.getresponse()
            body = json.loads(response.read())
            assert response.status == 200 and body['ok'], (role, section, response.status, body.get('error'))
        finally:
            connection.close()
        return role, (perf_counter() - start) * 1000

    requests = [(role, section, token) for _ in range(20) for role, detail, token in tokens
                for section in ('home', detail)]
    started = perf_counter()
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            samples = list(pool.map(read, requests))
        elapsed = perf_counter() - started
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    latency = sorted(value for _, value in samples)
    record_property('requests', len(latency))
    record_property('workers', 4)
    record_property('transport', 'loopback_http')
    record_property('requests_per_second', round(len(latency) / elapsed, 1))
    record_property('p50_ms', round(latency[len(latency) // 2], 1))
    record_property('p95_ms', round(latency[int(len(latency) * .95) - 1], 1))
    record_property('role_p95_ms', json.dumps({role: round(sorted(v for r, v in samples if r == role)[37], 1)
                                              for _, role, _ in roles}))


@pytest.fixture
def session_redis(app, monkeypatch):
    executable = shutil.which('redis-server')
    if not executable:
        pytest.skip('An isolated redis-server is required for session integration tests')
    with tempfile.TemporaryDirectory(prefix='tg-redis-') as directory:
        socket = str(Path(directory) / 'redis.sock')
        process = subprocess.Popen(
            [executable, '--port', '0', '--unixsocket', socket, '--unixsocketperm', '700',
             '--save', '', '--appendonly', 'no', '--dir', directory],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        client = redis.Redis(unix_socket_path=socket, decode_responses=True, socket_timeout=1)
        try:
            deadline = time.monotonic() + 3
            while True:
                try:
                    client.ping()
                    break
                except redis.RedisError:
                    if time.monotonic() > deadline or process.poll() is not None:
                        raise RuntimeError('Isolated Redis did not start')
                    time.sleep(.02)
            monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
            monkeypatch.setitem(app.extensions, 'telegram_session_redis', client)
            yield client
        finally:
            client.close()
            process.terminate()
            process.wait(timeout=5)


def test_sandbox_workspace_requires_synthetic_accounts_on_every_request(app, family, session_redis, monkeypatch):
    import app.utils.hooks as hooks

    # A previous request may have populated the shared maintenance cache in local mode.
    monkeypatch.setattr(hooks, '_last_maintenance_fetch', datetime.now(timezone.utc))
    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context(), app.test_client() as client:
        from scripts.ops.sandbox_telegram_poller import synthetic_identity
        assert not synthetic_identity(10101)
        assert client.post('/tg-app/api/session', json={'init_data': init_data(10101)}).status_code == 403
        user = db.session.get(User, 101)
        user.is_qa_pool = True
        db.session.commit()
        assert not synthetic_identity(10101)
        user = db.session.get(User, 101)
        user.username = 'oristera-telegram-qa-abcdef123456-parent'
        db.session.commit()
        assert synthetic_identity(10101)
        response = client.post('/tg-app/api/session', json={'init_data': init_data(10101, nonce='synthetic')})
        assert response.status_code == 200
        headers = {'Authorization': 'Bearer ' + response.json['token']}
        assert client.post('/tg-app/api/context', json={}, headers=headers).status_code == 200
        user = db.session.get(User, 101)
        user.is_qa_pool = False
        db.session.commit()
        assert not synthetic_identity(10101)
        denied = client.post('/tg-app/api/context', json={}, headers=headers)
        assert denied.status_code == 403 and denied.json['error'] == 'invalid_session'


def test_session_exchange_replay_revocation_and_link_check(app, family, session_redis):
    with app.test_client() as client:
        proof = init_data(10101)
        assert client.post('/tg-app/api/context', json={'init_data': proof}).status_code == 403
        assert client.post('/tg-app/api/session', json={'init_data': init_data(10101, age=301)}).status_code == 401
        response = client.post('/tg-app/api/session', json={'init_data': proof})
        assert response.status_code == 200 and response.headers['Cache-Control'] == 'no-store'
        token = response.json['token']
        assert client.post('/tg-app/api/session', json={'init_data': proof}).status_code == 401
        headers = {'Authorization': f'Bearer {token}'}
        assert client.post('/tg-app/api/context', json={}, headers=headers).status_code == 200
        sessions = client.post('/tg-app/api/session/list', json={}, headers=headers).json['sessions']
        assert len(sessions) == 1 and sessions[0]['session_id'] != token
        second = client.post('/tg-app/api/session', json={'init_data': init_data(10101, nonce='second')}).json['token']
        assert client.post('/tg-app/api/session/revoke', json={'action': 'all'}, headers=headers).status_code == 200
        for value in (token, second):
            assert client.post('/tg-app/api/context', json={}, headers={'Authorization': f'Bearer {value}'}).status_code == 403
        third = client.post('/tg-app/api/session', json={'init_data': init_data(10101, nonce='third')}).json['token']
        UserProfile.query.filter_by(user_id=101).update({'telegram_chat_id': None})
        db.session.commit()
        assert client.post('/tg-app/api/context', json={}, headers={'Authorization': f'Bearer {third}'}).status_code == 403


def test_signed_proof_rejects_duplicate_fields_and_malformed_user(app, family):
    from app.telegram.mini_app import validate_init_data
    proof = init_data(10101)
    assert validate_init_data(proof + '&auth_date=1', TOKEN) is None
    assert validate_init_data(['not a string'], TOKEN) is None
    with app.test_client() as client:
        values = {'auth_date': str(int(time.time())), 'user': '[]'}
        check = '\n'.join(f'{key}={value}' for key, value in sorted(values.items()))
        secret = hmac.new(b'WebAppData', TOKEN.encode(), hashlib.sha256).digest()
        values['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        assert client.post('/tg-app/api/context', json={'init_data': urlencode(values)}).status_code == 403


def test_parent_bot_child_navigation_keeps_scope(app, family, session_redis, monkeypatch):
    import asyncio
    from unittest.mock import patch
    from app.telegram.v3.screens import workspace as screen
    from app.telegram.workspace import WorkspaceError

    parent = family['users'][101]
    token = screen._put(parent, 'parent', {'section': 'children', 'page': 1, 'search': '',
                                          'period': 'week', 'child_id': None, 'item_id': 203,
                                          'submission_id': None})
    monkeypatch.setattr(screen, 'get_mini_app_url', lambda: 'https://sandbox.example/tg-app')
    with patch.object(screen, 'render_screen', new_callable=AsyncMock) as render:
        asyncio.run(screen.show_item(None, parent, 'parent', token))
        markup = render.call_args.args[2].inline_keyboard
        callbacks = [b.callback_data for row in markup for b in row if b.callback_data]
        action = next(c for c in callbacks if c.startswith('v3:work:result:'))
        saved = screen._get(parent, 'parent', action.rsplit(':', 1)[1])
        assert saved['section'] == 'schedule' and saved['child_id'] == 203
        assert not any('homework' in c for c in callbacks)
    url = screen._app_button('parent', 'children', {'id': 203, 'badge': 'schedule_only'}).web_app.url
    assert 'section=schedule' in url and 'child_id=203' in url
    url = screen._app_button('student', 'tasks', {'id': 42}).web_app.url
    assert 'section=tasks' in url and 'task_id=42' in url and 'item_id=' not in url
    FamilyTie.query.filter_by(parent_id=101, student_id=103).update({'is_confirmed': False})
    db.session.commit()
    with pytest.raises(WorkspaceError):
        asyncio.run(screen.show_list(None, parent, 'parent', 'schedule', child_id=203))


def test_navigation_back_and_temporary_cards_are_scoped(app, session_redis):
    import asyncio
    from app.telegram.v3 import navigation as nav, router
    from unittest.mock import patch

    bot = SimpleNamespace(edit_message_text=AsyncMock(), delete_message=AsyncMock(),
                          send_message=AsyncMock(return_value=SimpleNamespace(message_id=55)))
    chat = SimpleNamespace(id=10101, type='private')
    query = SimpleNamespace(data='v3:stu:hw:urgent:2', message=SimpleNamespace(message_id=42), answer=AsyncMock())
    update = SimpleNamespace(effective_chat=chat, effective_user=SimpleNamespace(id=10101),
                             callback_query=query, get_bot=lambda: bot)
    routes = []

    async def dispatch(update, context, route):
        routes.append(route)
        await nav.render_navigation(update, 'Экран', None)

    with app.app_context(), patch.object(router, '_dispatch_v3_callback', dispatch):
        nav.save_state(chat.id, 42, [nav.HOME])
        asyncio.run(router.handle_v3_callback(update, None))
        assert nav.get_state(chat.id)['stack'] == [nav.HOME, 'v3:stu:hw:urgent:2']
        query.data = 'v3:nav:back'
        asyncio.run(router.handle_v3_callback(update, None))
        assert routes == ['v3:stu:hw:urgent:2', nav.HOME]
        assert nav.get_state(chat.id)['stack'] == [nav.HOME]
        query.data = 'v3:nav:guide'
        asyncio.run(router.handle_v3_callback(update, None))
        markup = bot.send_message.await_args.kwargs['reply_markup']
        hide = markup.inline_keyboard[-1][0].callback_data
        assert nav.get_state(chat.id)['message_id'] == 42
        query.data = hide
        asyncio.run(router.handle_v3_callback(update, None))
        bot.delete_message.assert_not_awaited()
        query.message.message_id = 55
        asyncio.run(router.handle_v3_callback(update, None))
        bot.delete_message.assert_awaited_once_with(chat_id=chat.id, message_id=55)
        assert nav.get_state(chat.id)['message_id'] == 42
        query.data = 'v3:bc:send'
        asyncio.run(router.handle_v3_callback(update, None))
        assert len(routes) == 2
        assert not nav.read_route('v3:bc:send')


def test_link_code_is_one_time_and_draft_survives_restart(app, family, session_redis):
    from app.telegram.linking import unlink_telegram_identity
    from app.telegram.v3.router import attempt_link_by_code_or_token
    from app.telegram.v3.screens import broadcast

    user = family['users'][105]
    profile = UserProfile.query.filter_by(user_id=105).one()
    unlink_telegram_identity(db.session, user=user, profile=profile)
    profile.telegram_link_code = 'BS-ABC123'
    profile.telegram_link_code_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
    db.session.commit()
    with app.app_context():
        ok, _, linked = attempt_link_by_code_or_token(55555, SimpleNamespace(id=55555, username='qa'), 'BS-ABC123')
        assert ok and linked.id == 105
        assert not attempt_link_by_code_or_token(55556, SimpleNamespace(id=55556), 'BS-ABC123')[0]
        draft = broadcast.get_or_create_draft(105)
        draft.text = 'Synthetic draft'
        broadcast.save_persistent_draft(105)
        broadcast._DRAFTS.clear()
        broadcast.load_persistent_draft(105)
        assert broadcast.get_or_create_draft(105).text == 'Synthetic draft'
        broadcast.clear_draft(105)
        broadcast.save_persistent_draft(105)


def test_link_api_rejects_unbounded_ambiguous_and_reused_credentials(app, family, session_redis, monkeypatch):
    monkeypatch.setenv('BOT_INTERNAL_TOKEN', 'synthetic-internal-token')
    headers = {'X-Bot-Token': 'synthetic-internal-token'}
    with app.app_context():
        target = UserProfile.query.filter_by(user_id=102).one()
        other = UserProfile.query.filter_by(user_id=103).one()
        target.telegram_link_code = 'BS-ABCD1234'
        target.telegram_link_code_expires = None
        db.session.commit()
    with app.test_client() as client:
        def link(chat, **extra):
            return client.post('/api/telegram/link-bot', headers=headers,
                               json={'chat_id': chat, 'code': 'BS-ABCD1234', **extra})

        assert link(55501).status_code == 404
        with app.app_context():
            target = UserProfile.query.filter_by(user_id=102).one()
            other = UserProfile.query.filter_by(user_id=103).one()
            target.telegram_link_code_expires = datetime.now(timezone.utc) - timedelta(seconds=1)
            db.session.commit()
        assert link(55502).status_code == 410
        with app.app_context():
            target = UserProfile.query.filter_by(user_id=102).one()
            other = UserProfile.query.filter_by(user_id=103).one()
            target.telegram_link_code_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
            other.telegram_link_code = 'BS-ABCD1234'
            other.telegram_link_code_expires = target.telegram_link_code_expires
            db.session.commit()
        assert link(55503).status_code == 404
        with app.app_context():
            other = UserProfile.query.filter_by(user_id=103).one()
            other.telegram_link_code = other.telegram_link_code_expires = None
            db.session.commit()
        assert link(10103, force=True).status_code == 409
        with app.app_context():
            assert UserProfile.query.filter_by(user_id=103).one().telegram_chat_id == 10103
            db.session.get(User, 102).is_active = False
            db.session.commit()
        assert link(55504).status_code == 404
        with app.app_context():
            db.session.get(User, 102).is_active = True
            db.session.commit()
        assert link(55505).status_code == 200
        assert link(55506).status_code == 404
        assert link(0).status_code == 400
        assert link(1.5).status_code == 400


def test_admin_unlink_clears_legacy_identity_and_invalidates_sessions(app, family, session_redis):
    from app.telegram.linking import link_telegram_identity
    from app.telegram.v3.identity import resolve_user_identity

    with app.app_context():
        user = db.session.get(User, 102)
        link_telegram_identity(db.session, user=user, profile=user.profile, chat_id=10102)
        db.session.add(User(id=107, username='qa-admin-unlink', role='admin', is_active=True))
        db.session.commit()
    with app.test_client() as telegram:
        exchange = telegram.post('/tg-app/api/session', json={'init_data': init_data(10102, nonce='unlink')})
        assert exchange.status_code == 200
        headers = {'Authorization': 'Bearer ' + exchange.json['token']}
        assert telegram.post('/tg-app/api/workspace', headers=headers, json={'section': 'home'}).status_code == 200
        with app.test_client() as admin:
            with admin.session_transaction() as session:
                session['_user_id'], session['_fresh'] = '107', True
            assert admin.post('/student/202/telegram/unlink').status_code == 302
        with app.app_context():
            user = db.session.get(User, 102)
            assert user.telegram_id is user.telegram_chat_id is user.tg_id is user.telegram_linked_at is None
            assert user.profile.telegram_chat_id is None
            assert resolve_user_identity(10102) == (None, None)
        assert telegram.post('/tg-app/api/workspace', headers=headers, json={'section': 'home'}).status_code == 403


def test_link_and_unlink_require_csrf_for_browser_sessions(app, family):
    from flask_wtf.csrf import generate_csrf

    app.config['WTF_CSRF_ENABLED'] = True

    @app.get('/qa-csrf-token')
    def qa_csrf_token():
        return generate_csrf()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session['_user_id'], session['_fresh'] = '102', True
        for path in ('/api/telegram/link-code', '/api/telegram/generate_auth_code', '/api/telegram/unlink',
                     '/api/telegram/toggle-notifications'):
            assert client.post(path).status_code == 403
        token = client.get('/qa-csrf-token').text
        headers = {'X-CSRFToken': token}
        assert client.post('/api/telegram/link-code', headers=headers).status_code == 200
        assert client.post('/api/telegram/toggle-notifications', headers=headers, json={'enabled': False}).status_code == 200
        assert client.post('/api/telegram/toggle-notifications', headers=headers, json={'enabled': 'false'}).status_code == 400
        assert client.post('/api/telegram/unlink', headers=headers).status_code == 200


def test_link_code_is_consumed_once_under_postgres_concurrency(app, family, session_redis):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.models import UserNotification
    from app.telegram.v3.router import attempt_link_by_code_or_token

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Row-lock qualification requires PostgreSQL')
        profile = UserProfile.query.filter_by(user_id=102).one()
        profile.telegram_link_code = 'BS-ABCD1234'
        profile.telegram_link_code_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
        db.session.commit()

    start = Barrier(2, timeout=10)

    def consume(chat_id):
        with app.app_context():
            start.wait()
            success, _, user = attempt_link_by_code_or_token(
                chat_id, SimpleNamespace(id=chat_id, username=None), 'BS-ABCD1234')
            return chat_id if success and user.id == 102 else None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(consume, (55571, 55572)))
    winners = [chat_id for chat_id in results if chat_id is not None]
    assert len(winners) == 1
    with app.app_context():
        profile = UserProfile.query.filter_by(user_id=102).one()
        assert profile.telegram_chat_id == winners[0] and profile.telegram_link_code is None
        assert db.session.get(User, 102).telegram_id == winners[0]
        assert UserNotification.query.filter_by(user_id=102, kind='telegram_account_linked').count() == 1


def test_linking_requires_a_private_chat_matching_the_sender(app, family):
    from app.telegram.v3.router import attempt_link_by_code_or_token

    with app.app_context():
        for chat_id, sender in ((-100123, 123), (123, 456)):
            success, _, user = attempt_link_by_code_or_token(
                chat_id, SimpleNamespace(id=sender), 'BS-ABCD1234')
            assert not success and user is None


def test_admin_link_request_is_bound_to_sender_and_consumed_once(app, family):
    import asyncio
    from app.models import TelegramStartLead, TelegramDelivery
    from app.telegram.handlers import _cb_admin_link_confirm
    from app.telegram.linking import TelegramLinkInvalid, lock_link_profile, unlink_telegram_identity

    with app.app_context():
        admin = User(id=107, username='qa-link-admin', role='admin', is_active=True)
        db.session.add(admin)
        db.session.flush()
        db.session.add(UserProfile(user_id=107, telegram_chat_id=10107))
        target = db.session.get(User, 102)
        unlink_telegram_identity(db.session, user=target, profile=target.profile)
        db.session.add(TelegramStartLead(telegram_chat_id=55533, telegram_username='qa_target'))
        db.session.commit()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['_user_id'], session['_fresh'] = '107', True
        assert client.post('/student/202/telegram/link-request', data={'telegram_username': '@qa_target'}).status_code == 302

    with app.app_context():
        delivery = TelegramDelivery.query.filter(TelegramDelivery.dedupe_key.like('telegram:student-link-request:%')).one()
        callback = delivery.payload['reply_markup']['inline_keyboard'][0][0]['callback_data']
        profile = UserProfile.query.filter_by(user_id=102).one()
        assert profile.telegram_chat_id is None and profile.telegram_link_token
        with pytest.raises(TelegramLinkInvalid):
            lock_link_profile(db.session, token=profile.telegram_link_token)
        db.session.rollback()

        def query(chat_id, chat_type='private', sender_id=None):
            message = SimpleNamespace(chat=SimpleNamespace(id=chat_id, type=chat_type),
                                      reply_text=AsyncMock(), edit_text=AsyncMock())
            return SimpleNamespace(message=message, from_user=SimpleNamespace(
                id=sender_id if sender_id is not None else chat_id, username='qa_target'))

        for invalid in (query(55534), query(55533, 'group'), query(55533, sender_id=55534)):
            asyncio.run(_cb_admin_link_confirm(invalid, callback))
            invalid.message.reply_text.assert_awaited_once()
        db.session.get(User, 107).is_active = False
        db.session.commit()
        revoked = query(55533)
        asyncio.run(_cb_admin_link_confirm(revoked, callback))
        revoked.message.reply_text.assert_awaited_once()
        db.session.get(User, 107).is_active = True
        db.session.commit()
        accepted = query(55533)
        asyncio.run(_cb_admin_link_confirm(accepted, callback))
        accepted.message.edit_text.assert_awaited_once()
        assert db.session.get(User, 102).telegram_id == 55533
        replay = query(55533)
        asyncio.run(_cb_admin_link_confirm(replay, callback))
        replay.message.reply_text.assert_awaited_once()


def test_admin_link_request_expires_and_cannot_change_requester(app, family):
    from app.telegram.linking import create_admin_link_request, lock_admin_link_request, TelegramLinkInvalid

    with app.app_context():
        db.session.add(User(id=107, username='qa-link-admin', role='admin', is_active=True))
        db.session.commit()
        profile = UserProfile.query.filter_by(user_id=102).one()
        callback, _ = create_admin_link_request(db.session, profile, chat_id=55533, admin_id=107)
        db.session.commit()
        _, nonce, _ = callback.split(':')
        with pytest.raises(TelegramLinkInvalid):
            lock_admin_link_request(db.session, nonce=nonce, chat_id=55533, admin_id=108)
        db.session.rollback()
        profile = UserProfile.query.filter_by(user_id=102).one()
        profile.telegram_link_token_expires = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.session.commit()
        with pytest.raises(TelegramLinkInvalid, match='expired_code'):
            lock_admin_link_request(db.session, nonce=nonce, chat_id=55533, admin_id=107)
        db.session.rollback()


def test_bot_admin_link_request_uses_bound_outbox_challenge(app, family):
    import asyncio
    from app.models import TelegramStartLead, TelegramDelivery
    from app.telegram.handlers import _handle_admin_tg_link_username
    from app.telegram.linking import lock_admin_link_request, unlink_telegram_identity

    with app.app_context():
        db.session.add(User(id=107, username='qa-link-admin', role='admin', is_active=True))
        db.session.flush()
        db.session.add(UserProfile(user_id=107, telegram_chat_id=10107))
        target = db.session.get(User, 102)
        unlink_telegram_identity(db.session, user=target, profile=target.profile)
        db.session.add(TelegramStartLead(telegram_chat_id=55533, telegram_username='qa_target'))
        db.session.commit()
        update = SimpleNamespace(message=SimpleNamespace(text='@qa_target', reply_text=AsyncMock()))
        context = SimpleNamespace(user_data={'admin_tg_link_target': {}})
        asyncio.run(_handle_admin_tg_link_username(update, context, {
            'student_user_id': 102, 'student_id': 202, 'admin_user_id': 107, 'student_name': 'Child A'}))
        delivery = TelegramDelivery.query.filter(TelegramDelivery.dedupe_key.like('telegram:student-link-request:%')).one()
        callback = delivery.payload['reply_markup']['inline_keyboard'][0][0]['callback_data']
        _, nonce, admin_id = callback.split(':')
        profile, admin = lock_admin_link_request(db.session, nonce=nonce, chat_id=55533, admin_id=int(admin_id))
        assert profile.user_id == 102 and admin.id == 107 and profile.telegram_chat_id is None
        assert 'admin_tg_link_target' not in context.user_data
        update.message.reply_text.assert_awaited_once()
        db.session.rollback()


def test_unlink_refreshes_legacy_fields_after_concurrent_link(app, family):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from app.telegram.linking import link_telegram_identity, lock_link_profile, unlink_telegram_identity
    from app.telegram.v3.identity import resolve_user_identity

    with app.app_context():
        if db.engine.dialect.name != 'postgresql':
            pytest.skip('Concurrent revocation requires PostgreSQL')
        profile = UserProfile.query.filter_by(user_id=102).one()
        profile.telegram_link_code = 'BS-ABCD1234'
        profile.telegram_link_code_expires = datetime.now(timezone.utc) + timedelta(minutes=10)
        db.session.commit()
    loaded, linked = Event(), Event()

    def revoke():
        with app.app_context():
            user = db.session.get(User, 102)
            profile = user.profile
            loaded.set()
            assert linked.wait(10)
            unlink_telegram_identity(db.session, user=user, profile=profile)
            db.session.commit()

    def link():
        assert loaded.wait(10)
        try:
            with app.app_context():
                profile = lock_link_profile(db.session, code='BS-ABCD1234')
                link_telegram_identity(db.session, user=profile.user, profile=profile, chat_id=55533)
                db.session.commit()
        finally:
            linked.set()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(revoke), pool.submit(link)]
        for future in futures:
            future.result(timeout=15)
    with app.app_context():
        assert resolve_user_identity(55533) == (None, None)
        user = db.session.get(User, 102)
        assert user.telegram_id is user.telegram_chat_id is user.tg_id is None
        assert user.profile.telegram_chat_id is None


def test_unlink_cancels_pending_admin_request(app, family):
    from app.telegram.linking import create_admin_link_request, lock_admin_link_request, TelegramLinkInvalid, unlink_telegram_identity

    with app.app_context():
        db.session.add(User(id=107, username='qa-link-admin', role='admin', is_active=True))
        db.session.commit()
        user = db.session.get(User, 102)
        unlink_telegram_identity(db.session, user=user, profile=user.profile)
        db.session.commit()
        callback, _ = create_admin_link_request(db.session, user.profile, chat_id=55533, admin_id=107)
        db.session.commit()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['_user_id'], session['_fresh'] = '102', True
        assert client.post('/api/telegram/unlink').status_code == 200
    with app.app_context():
        with pytest.raises(TelegramLinkInvalid):
            lock_admin_link_request(db.session, nonce=callback.split(':')[1], chat_id=55533, admin_id=107)
        db.session.rollback()


def test_creator_bootstrap_uses_only_configured_id_and_never_promotes_users(app, family, monkeypatch):
    from app.telegram import handlers
    from app.telegram.linking import unlink_telegram_identity

    monkeypatch.setattr(handlers, 'BOOTSTRAP_CREATOR_CHAT_ID', 55599)
    monkeypatch.setattr(handlers, '_track_start_lead', lambda *args, **kwargs: None)
    assert not handlers._creator_identity_matches(55598, 'eohada')
    assert not handlers._creator_identity_matches(0, 'eohada')
    with app.app_context():
        creator = User(id=107, username='qa-creator', role='creator', is_active=True)
        db.session.add(creator)
        db.session.flush()
        db.session.add(UserProfile(user_id=107, telegram_chat_id=55598))
        db.session.commit()
        assert handlers._ensure_bootstrap_creator_link(55599, tg_username='eohada') is None
        creator = db.session.get(User, 107)
        unlink_telegram_identity(db.session, user=creator, profile=creator.profile)
        db.session.commit()
        result = handlers._ensure_bootstrap_creator_link(55599, tg_username='qa-creator')
        assert result['id'] == 107 and result['role'] == 'creator'
        assert db.session.get(User, 102).role == 'student'


def test_legacy_callbacks_reject_old_link_requests_and_inactive_accounts(app, family, monkeypatch):
    import asyncio
    from app.telegram import handlers
    from app.telegram.compat import get_user_by_chat_id

    monkeypatch.setattr(handlers, 'touch_telegram_activity', lambda _: None)
    query = SimpleNamespace(data='admin_link_confirm:102:107', answer=AsyncMock(),
                            message=SimpleNamespace(reply_text=AsyncMock()))
    update = SimpleNamespace(callback_query=query, effective_chat=SimpleNamespace(id=10102))
    with app.app_context():
        assert get_user_by_chat_id(db.session, 10102)['id'] == 102
        db.session.get(User, 102).is_active = False
        db.session.commit()
        assert get_user_by_chat_id(db.session, 10102) is None
        asyncio.run(handlers.callback_handler(update, SimpleNamespace()))
        query.message.reply_text.assert_awaited_once()
        assert UserProfile.query.filter_by(user_id=102).one().telegram_chat_id == 10102


def test_legacy_telegram_tracking_never_creates_schema(app, family, monkeypatch):
    from app.models import TelegramStartLead
    from app.telegram.handlers import _track_start_lead

    def forbid_schema_changes(*args, **kwargs):
        raise AssertionError('Runtime schema creation is forbidden')

    monkeypatch.setattr(db, 'create_all', forbid_schema_changes)
    with app.app_context():
        _track_start_lead(55533, tg_username='qa_target')
        assert TelegramStartLead.query.filter_by(telegram_chat_id=55533).one().telegram_username == 'qa_target'


def test_workspace_roles_scopes_and_task_commands(app, family, session_redis, monkeypatch):
    from app.models import Lesson, Student
    monkeypatch.setenv('BOOSTUDY_TIMESPACE_PERSONAL_ENABLED', '1')
    with app.app_context():
        Student.query.filter_by(student_id=202).update({'mentor_id': 104, 'lessons_balance': 7})
        Student.query.filter_by(student_id=203).update({'mentor_id': 105, 'lessons_balance': 11})
        now = datetime.now(timezone.utc)
        db.session.add_all([
            Lesson(student_id=202, teacher_id=104, topic='Own lesson', lesson_date=now + timedelta(hours=1), status='planned'),
            Lesson(student_id=202, teacher_id=105, topic='Other teacher lesson', lesson_date=now + timedelta(hours=2), status='planned'),
            Lesson(student_id=203, teacher_id=105, topic='Child B lesson', lesson_date=now + timedelta(hours=3), status='planned'),
        ])
        for uid, role in [(106, 'admin'), (107, 'creator')]:
            db.session.add(User(id=uid, username=f'qa-{uid}', role=role, is_active=True))
            db.session.flush()
            db.session.add(UserProfile(user_id=uid, telegram_chat_id=10000 + uid))
        db.session.commit()
    with app.test_client() as client:
        def auth(uid):
            proof = init_data(10000 + uid, nonce=f'workspace-{uid}')
            token = client.post('/tg-app/api/session', json={'init_data': proof}).json['token']
            return {'Authorization': f'Bearer {token}'}
        headers = {uid: auth(uid) for uid in range(101, 108)}
        def view(uid, section='home', **kw):
            return client.post('/tg-app/api/workspace', headers=headers[uid],
                               json={'section': section, **kw})
        for uid in (101, 102, 104, 106, 107):
            response = view(uid)
            assert response.status_code == 200, (uid, response.json)
            assert response.json['sections'] and response.json['contexts']
        teacher = view(104, 'schedule', period='upcoming').json['items']
        assert [x['title'] for x in teacher] == ['Own lesson']
        parent = view(101, 'schedule', period='upcoming', child_id=203)
        assert [x['title'] for x in parent.json['items']] == ['Child B lesson']
        assert view(101, 'homework', child_id=203).status_code == 404
        assert view(101, 'finance', child_id=203).status_code == 404
        assert view(101, 'students').status_code == 403
        assert view(102, 'users').status_code == 403
        assert view(102, 'home', context='creator').status_code == 403
        def command(uid, action, data):
            return client.post('/tg-app/api/workspace/command', headers=headers[uid],
                               json={'context': 'student', 'action': action, 'data': data})
        payload = {'title': 'Synthetic task', 'idempotency_key': 'synthetic-task-key-123'}
        created = command(102, 'task.create', payload)
        assert created.status_code == 200, created.json
        task_id = created.json['id']
        assert command(102, 'task.create', payload).json['replay'] is True
        assert view(102, 'task_detail', id=task_id).json['title'] == 'Synthetic task'
        assert view(103, 'task_detail', id=task_id).status_code == 404
        assert command(103, 'task.update', {'id': task_id, 'revision': 1, 'status': 'completed', 'confirmed': True}).status_code == 404
        assert command(102, 'task.update', {'id': task_id, 'revision': 1, 'status': 'completed'}).status_code == 400
        assert command(102, 'task.update', {'id': task_id, 'revision': 1, 'status': 'completed', 'confirmed': True}).status_code == 200
        assert command(102, 'task.update', {'id': task_id, 'revision': 1, 'status': 'active'}).status_code == 409
        assert view(102, 'tasks').json['items'][0]['badge'] == 'completed'
        assert command(102, 'notification.preference', {'kind': 'not-a-kind', 'enabled': False}).status_code == 400


def test_workspace_delivery_and_timezone_settings_are_scoped(app, family, session_redis):
    with app.test_client() as client:
        def auth(uid):
            proof = init_data(10000 + uid, nonce=f'settings-{uid}')
            token = client.post('/tg-app/api/session', json={'init_data': proof}).json['token']
            return {'Authorization': f'Bearer {token}'}

        student, other = auth(102), auth(103)

        def command(headers, action, data):
            return client.post('/tg-app/api/workspace/command', headers=headers,
                               json={'context': 'student', 'action': action, 'data': data})

        def settings(headers):
            return client.post('/tg-app/api/workspace', headers=headers,
                               json={'context': 'student', 'section': 'settings'}).json

        assert command(student, 'notification.schedule',
                       {'enabled': True, 'quiet_start': 22, 'quiet_end': 8}).status_code == 200
        assert settings(student)['delivery'] == {'enabled': True, 'quiet_start': 22, 'quiet_end': 8}
        assert settings(other)['delivery']['quiet_start'] is None
        for start, end in ((22, 22), (24, 8), (True, 8), (None, 8)):
            assert command(student, 'notification.schedule',
                           {'enabled': True, 'quiet_start': start, 'quiet_end': end}).status_code == 400
        assert command(student, 'timezone.update', {'timezone': 'America/New_York'}).status_code == 400
        assert command(student, 'timezone.update', {'timezone': 'invalid/zone', 'confirmed': True}).status_code == 400
        assert command(student, 'timezone.update', {'timezone': 'America/New_York', 'confirmed': True}).status_code == 200
        home = client.post('/tg-app/api/workspace', headers=student,
                           json={'context': 'student', 'section': 'home'}).json
        assert home['timezone'] == 'America/New_York'
        assert command(student, 'notification.schedule',
                       {'enabled': False, 'quiet_start': None, 'quiet_end': None}).status_code == 200
        assert settings(student)['delivery'] == {'enabled': False, 'quiet_start': None, 'quiet_end': None}


def test_priority_preferences_are_role_scoped_and_rechecked_before_delivery(app, family, session_redis, monkeypatch):
    from app.telegram.delivery import claim_due_deliveries, deliver_one, enqueue_delivery
    from app.telegram.user_notify import is_notification_enabled_for_user, priority_preferences

    with app.test_client() as client:
        token = client.post('/tg-app/api/session', json={'init_data': init_data(10102, nonce='priority')}).json['token']
        headers = {'Authorization': f'Bearer {token}'}

        def command(priority, enabled):
            return client.post('/tg-app/api/workspace/command', headers=headers, json={
                'context': 'student', 'action': 'notification.priority',
                'data': {'priority': priority, 'enabled': enabled}})

        row = enqueue_delivery(102, 'Synthetic news', kind='news', dedupe_key='priority:queued')
        db.session.commit()
        assert is_notification_enabled_for_user(102, 'student', 'news')
        assert command('critical', False).status_code == 400
        assert command('informational', 'false').status_code == 400
        assert command('informational', False).status_code == 200
        assert not priority_preferences(102, 'student')['informational']
        assert priority_preferences(102, 'teacher')['informational']
        assert not is_notification_enabled_for_user(102, 'student', 'news')
        assert is_notification_enabled_for_user(103, 'student', 'news')
        assert is_notification_enabled_for_user(102, 'student', 'lesson_reminder')
        assert row.delivery_id in claim_due_deliveries()
        monkeypatch.setattr('app.telegram.delivery.send_telegram_message', lambda *a, **k: pytest.fail('unexpected send'))
        assert deliver_one(row.delivery_id)['reason'] == 'disabled_by_preference'
        assert command('informational', True).status_code == 200
        assert is_notification_enabled_for_user(102, 'student', 'news')


def test_notification_categories_are_scoped_atomic_and_preserve_required_events(app, family, session_redis, monkeypatch):
    import app.telegram.user_notify as notify
    from app.models import UserNotificationPreference
    from app.telegram.registry import NotificationTypeDefinition, NotificationTypeRegistry

    monkeypatch.setitem(NotificationTypeRegistry._types, 'qa_required', NotificationTypeDefinition(
        kind='qa_required', title='Required', category='lessons', description='',
        supported_roles=('student',), allow_opt_out=False, priority='critical'))

    with app.test_client() as client:
        token = client.post('/tg-app/api/session', json={'init_data': init_data(10102, nonce='category')}).json['token']
        headers = {'Authorization': f'Bearer {token}'}

        def command(category, enabled):
            return client.post('/tg-app/api/workspace/command', headers=headers, json={
                'context': 'student', 'action': 'notification.category',
                'data': {'category': category, 'enabled': enabled}})

        def settings():
            return client.post('/tg-app/api/workspace', headers=headers,
                               json={'context': 'student', 'section': 'settings'}).json

        kinds = [d.kind for d in NotificationTypeRegistry.list_for_role_and_category('student', 'lessons')
                 if d.allow_opt_out]
        assert len(kinds) > 1
        original = notify._set_preference_record
        calls = []
        def fail_second(*args, **kwargs):
            calls.append(args[2])
            if len(calls) == 2:
                db.session.flush()
                raise RuntimeError('synthetic failure')
            return original(*args, **kwargs)
        with monkeypatch.context() as patch:
            patch.setattr(notify, '_set_preference_record', fail_second)
            with pytest.raises(RuntimeError, match='synthetic failure'):
                notify.set_category_preference(102, 'student', 'lessons', False)
        assert UserNotificationPreference.query.filter_by(user_id=102, role='student').filter(
            UserNotificationPreference.event_kind.in_(kinds)).count() == 0
        assert command([], False).status_code == 400
        assert command('lessons', 'false').status_code == 400
        assert command('unknown-category', False).status_code == 400
        assert command('lessons', False).status_code == 200
        assert not UserNotificationPreference.query.filter_by(user_id=102, event_kind='qa_required').first()
        assert [k for k in kinds if notify.is_notification_enabled_for_user(102, 'student', k)] == []
        assert notify.is_notification_enabled_for_user(103, 'student', 'lesson_scheduled')
        assert notify.get_user_notification_preference(102, 'parent', 'lesson_scheduled')[0]
        category = next(c for c in settings()['categories'] if c['category'] == 'lessons')
        assert category['enabled_count'] == 0 and category['count'] == len(kinds)

        calls.clear()
        with monkeypatch.context() as patch:
            patch.setattr(notify, '_set_preference_record', fail_second)
            with pytest.raises(RuntimeError, match='synthetic failure'):
                notify.set_category_preference(102, 'student', 'lessons', True)
        assert all(not notify.get_user_notification_preference(102, 'student', k)[0] for k in kinds)
        assert command('lessons', True).status_code == 200
        assert all(notify.get_user_notification_preference(102, 'student', k)[0] for k in kinds)
        assert not UserNotificationPreference.query.filter_by(user_id=102, role='student', event_kind='system_critical_error').first()

    import asyncio
    from app.telegram.v3.navigation import read_route
    from app.telegram.v3.screens.workspace import _get, handle
    render = AsyncMock()
    monkeypatch.setattr('app.telegram.v3.screens.workspace.render_screen', render)
    with app.app_context():
        student = db.session.get(User, 102)
        asyncio.run(handle(None, student, 'student', 'categories', []))
        assert any(b.callback_data == 'v3:work:category:lessons'
                   for row in render.await_args.args[2].inline_keyboard for b in row)
        assert read_route('v3:work:category:lessons')
        asyncio.run(handle(None, student, 'student', 'category', ['lessons']))
        route = render.await_args.args[2].inline_keyboard[1][0].callback_data
        token = route.rsplit(':', 1)[-1]
        assert _get(student, 'student', token)['data'] == {'category': 'lessons', 'enabled': False}
        update = SimpleNamespace(effective_chat=SimpleNamespace(id=10102))
        asyncio.run(handle(update, student, 'student', 'do', [token]))
        assert all(not notify.get_user_notification_preference(102, 'student', k)[0] for k in kinds)
        assert 'Включено: 0' in render.await_args.args[1]


def test_attendance_history_uses_recorded_statuses_and_schedule_scope(app, family, session_redis, monkeypatch):
    import asyncio
    from app.models import Lesson
    from app.telegram.v3.screens.workspace import handle

    now = datetime.now(timezone.utc)
    with app.app_context():
        db.session.get(Student, 202).mentor_id = 104
        db.session.add_all([
            Lesson(student_id=203, teacher_id=105, topic='Child B completed', lesson_date=now-timedelta(days=2), status='completed'),
            Lesson(student_id=203, teacher_id=105, topic='Child B missed', lesson_date=now-timedelta(days=3), status='missed'),
            Lesson(student_id=203, teacher_id=105, topic='Child B cancelled', lesson_date=now-timedelta(days=4), status='cancelled'),
            Lesson(student_id=203, teacher_id=105, topic='Child B unconfirmed', lesson_date=now-timedelta(days=5), status='planned'),
            Lesson(student_id=203, teacher_id=105, topic='Old missed', lesson_date=now-timedelta(days=40), status='missed'),
            Lesson(student_id=203, teacher_id=105, topic='Future missed', lesson_date=now+timedelta(days=1), status='missed'),
            Lesson(student_id=202, teacher_id=104, topic='Own completed', lesson_date=now-timedelta(days=2), status='completed'),
            Lesson(student_id=202, teacher_id=105, topic='Other missed', lesson_date=now-timedelta(days=2), status='missed'),
        ])
        db.session.commit()
    with app.test_client() as client:
        def view(uid, role, **data):
            proof = init_data(10000+uid, nonce=f'attendance-{uid}-{data["section"]}')
            token = client.post('/tg-app/api/session', json={'init_data': proof}).json['token']
            return client.post('/tg-app/api/workspace', headers={'Authorization': 'Bearer ' + token},
                               json={'context': role, **data})
        parent = view(101, 'parent', section='schedule', period='history', child_id=203).json
        assert parent['attendance'] == {'days': 30, 'completed': 1, 'missed': 1, 'cancelled': 1, 'unconfirmed': 1}
        assert view(101, 'parent', section='progress', child_id=203).status_code == 404
        teacher = view(104, 'teacher', section='schedule', period='history').json
        assert teacher['attendance']['completed'] == 1 and teacher['attendance']['missed'] == 0
        student = view(102, 'student', section='schedule', period='history').json
        assert student['attendance']['completed'] == 1 and student['attendance']['missed'] == 1
    render = AsyncMock()
    monkeypatch.setattr('app.telegram.v3.screens.workspace.render_screen', render)
    with app.app_context():
        parent = db.session.get(User, 101)
        from app.telegram.digests import build_digest
        from zoneinfo import ZoneInfo
        day = now.astimezone(ZoneInfo('Europe/Moscow')).date() + timedelta(days=1)
        assert 'Пропущено уроков: 2' in build_digest(parent, 'parent', 'weekly', day)['text']
        from app.telegram.v3.screens.workspace import _put
        token = _put(parent, 'parent', {'section': 'schedule', 'page': 1, 'search': '',
                                        'period': 'history', 'child_id': 203})
        asyncio.run(handle(None, parent, 'parent', 'result', [token]))
        assert 'Посещаемость за 30 дней' in render.await_args.args[1]
        assert 'Проведено: 1 · Пропущено: 1' in render.await_args.args[1]


def test_optional_lesson_reminders_are_scoped_deduplicated_and_revocable(app, family, session_redis):
    from app.models import Lesson, TelegramDelivery
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.reminders import produce_lesson_reminders
    from app.telegram.user_notify import set_user_notification_preference

    with app.app_context():
        now = datetime.now(timezone.utc)
        db.session.get(Student, 202).mentor_id = 104
        FamilyTie.query.filter_by(parent_id=101, student_id=103).update({'is_confirmed': False})
        db.session.add_all([
            Lesson(student_id=202, teacher_id=104, topic='Soon', status='planned',
                   lesson_date=now + timedelta(minutes=29, seconds=30)),
            Lesson(student_id=202, teacher_id=104, topic='Later', status='planned',
                   lesson_date=now + timedelta(minutes=59, seconds=30)),
            Lesson(student_id=203, teacher_id=105, topic='Other', status='planned',
                   lesson_date=now + timedelta(minutes=29, seconds=30)),
        ])
        db.session.commit()
        for uid, role, kind in [(104, 'teacher', 'lesson_reminder_30'),
                                (101, 'parent', 'lesson_reminder_30'),
                                (102, 'student', 'lesson_reminder_30'),
                                (103, 'student', 'lesson_reminder_30'),
                                (102, 'student', 'lesson_reminder_60')]:
            set_user_notification_preference(uid, role, kind, not (role == 'student' and kind == 'lesson_reminder_30'))
        assert produce_lesson_reminders(now) == 3
        assert produce_lesson_reminders(now) == 0
        rows = TelegramDelivery.query.filter(TelegramDelivery.dedupe_key.like('telegram:workspace-lesson:%')).all()
        assert {(r.user_id, r.kind) for r in rows} == {
            (104, 'lesson_reminder_30'), (101, 'lesson_reminder_30'), (102, 'lesson_reminder_60')}
        assert all(validate_delivery_freshness(r)[0] for r in rows)
        FamilyTie.query.filter_by(parent_id=101, student_id=102).update({'is_confirmed': False})
        db.session.get(Student, 202).mentor_id = None
        set_user_notification_preference(102, 'student', 'lesson_reminder_60', False)
        db.session.commit()
        assert not validate_delivery_freshness(next(r for r in rows if r.user_id == 101))[0]
        assert not validate_delivery_freshness(next(r for r in rows if r.user_id == 104))[0]
        assert not validate_delivery_freshness(next(r for r in rows if r.user_id == 102))[0]


def test_workspace_owns_student_lesson_reminders_and_recovers_after_a_delayed_tick(app, family, monkeypatch):
    from app.models import Lesson, TelegramDelivery
    from app.tasks.telegram_lesson_reminders import send_lesson_30min_reminder, telegram_lesson_reminders_task
    from app.telegram.reminders import produce_lesson_reminders
    from app.telegram.user_notify import set_user_notification_preference

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_LESSON_REMINDERS_DISABLED', '0')
    with app.app_context():
        now = datetime.now(timezone.utc)
        lessons = [Lesson(student_id=202, teacher_id=104, topic=topic, status='planned',
                          lesson_date=now + timedelta(minutes=26)) for topic in ('Delayed', 'Legacy')]
        db.session.add_all(lessons)
        db.session.commit()
        assert send_lesson_30min_reminder(lessons[1])
        assert telegram_lesson_reminders_task.run() == {'ok': True, 'sent': 0}
        assert produce_lesson_reminders(now) == 1
        assert produce_lesson_reminders(now) == 0
        assert not send_lesson_30min_reminder(lessons[0])
        assert TelegramDelivery.query.filter_by(user_id=102, kind='lesson_reminder_30').count() == 2
        row = TelegramDelivery.query.filter_by(user_id=102, kind='lesson_reminder_30').filter(
            TelegramDelivery.dedupe_key.like('telegram:lesson-reminder:%')).all()
        from app.telegram.lesson_rsvp import rsvp_signature
        expected = f'lesson_rsvp:ontime:{lessons[0].lesson_id}:{rsvp_signature(lessons[0].lesson_date)}'
        assert any(button.get('callback_data') == expected for delivery in row
                   for buttons in (delivery.payload.get('reply_markup') or {}).get('inline_keyboard', [])
                   for button in buttons)
        set_user_notification_preference(102, 'student', 'lesson_reminder_30', False)
        lessons[0].tg_reminder_30min_sent = False
        db.session.commit()
        assert produce_lesson_reminders(now) == 0


def test_lesson_rsvp_is_owned_replay_safe_and_revocable(app, family, monkeypatch):
    import asyncio
    from app.models import Lesson, TelegramDelivery, UserNotification
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.handlers import _cb_lesson_rsvp
    from app.telegram.lesson_rsvp import record_rsvp, rsvp_signature
    from app.telegram.workspace import WorkspaceError

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        creator = User(id=106, username='qa-creator', role='creator', is_active=True)
        db.session.add(creator)
        db.session.add(UserProfile(user_id=106, telegram_chat_id=10106))
        lesson = Lesson(student_id=202, teacher_id=104, topic='RSVP', status='planned',
                        lesson_date=datetime.now(timezone.utc) + timedelta(minutes=26))
        db.session.add(lesson)
        db.session.commit()
        signature = rsvp_signature(lesson.lesson_date)
        with pytest.raises(WorkspaceError):
            record_rsvp(10103, lesson.lesson_id, 'ontime', signature)
        with pytest.raises(WorkspaceError):
            record_rsvp(10102, lesson.lesson_id, 'ontime', 'bad-signature')
        message = SimpleNamespace(chat=SimpleNamespace(type='private', id=10102), text='Reminder',
                                  reply_markup=None, edit_reply_markup=AsyncMock())
        query = SimpleNamespace(from_user=SimpleNamespace(id=10102), message=message, answer=AsyncMock())
        callback = f'lesson_rsvp:ontime:{lesson.lesson_id}:{signature}'
        asyncio.run(_cb_lesson_rsvp(query, callback))
        assert record_rsvp(10102, lesson.lesson_id, 'ontime', signature)['replay'] is True
        with pytest.raises(WorkspaceError, match='idempotency_conflict'):
            record_rsvp(10102, lesson.lesson_id, 'late', signature)
        assert UserNotification.query.filter_by(user_id=106, kind='lesson_reminder_response').count() == 1
        delivery = TelegramDelivery.query.filter_by(user_id=106, kind='lesson_reminder_response').one()
        assert validate_delivery_freshness(delivery)[0]
        lesson.lesson_date += timedelta(minutes=2)
        db.session.commit()
        assert not validate_delivery_freshness(delivery)[0]
        query.from_user.id = 10103
        asyncio.run(_cb_lesson_rsvp(query, callback))
        query.answer.assert_awaited_with('Ответ недоступен или устарел.', show_alert=True)


def test_deadline_windows_respect_preferences_and_changed_deadlines(app, family, session_redis):
    from app.models import TelegramDelivery
    from app.tasks.telegram_deadlines import telegram_deadline_reminders_task
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.user_notify import set_user_notification_preference

    with app.app_context():
        assignment = db.session.get(Assignment, family['assignment'])
        assignment.deadline = datetime.now(timezone.utc) + timedelta(hours=1)
        db.session.get(Assignment, family['other']).is_active = False
        db.session.get(Submission, family['submission']).status = 'ASSIGNED'
        db.session.commit()
        set_user_notification_preference(102, 'student', 'assignment_deadline_1h', False)
        assert telegram_deadline_reminders_task.run()['sent'] == 0
        set_user_notification_preference(102, 'student', 'assignment_deadline_1h', True)
        assert telegram_deadline_reminders_task.run()['sent'] == 1
        assert telegram_deadline_reminders_task.run()['sent'] == 0
        row = TelegramDelivery.query.filter_by(kind='assignment_deadline_1h').one()
        assert validate_delivery_freshness(row)[0]
        payload = row.payload
        row.payload = {**payload, 'meta': {**payload['meta'],
            'expires_at': (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()}}
        assert not validate_delivery_freshness(row)[0]
        row.payload = payload
        assignment.deadline += timedelta(hours=2)
        db.session.commit()
        assert not validate_delivery_freshness(row)[0]
        assignment.deadline = datetime.now(timezone.utc) + timedelta(minutes=75)
        db.session.commit()
        assert telegram_deadline_reminders_task.run()['sent'] == 1
        assert telegram_deadline_reminders_task.run()['sent'] == 0
        rows = TelegramDelivery.query.filter_by(kind='assignment_deadline_1h').all()
        assert len(rows) == 2 and sum(validate_delivery_freshness(r)[0] for r in rows) == 1


def test_deadline_reminder_is_deferred_during_quiet_hours(app, family, session_redis, monkeypatch):
    from app.models import TelegramDelivery
    from app.tasks.telegram_deadlines import produce_deadline_reminders
    from app.telegram.delivery import deliver_one
    from app.telegram.user_notify import set_user_notification_preference

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setattr('app.telegram.user_notify._in_quiet_hours', lambda profile: True)
    monkeypatch.setattr('app.telegram.delivery._in_quiet_hours', lambda profile: True)
    release = datetime.now(timezone.utc) + timedelta(minutes=10)
    monkeypatch.setattr('app.telegram.delivery._quiet_release', lambda profile: release)
    with app.app_context():
        db.session.get(Assignment, family['assignment']).deadline = datetime.now(timezone.utc) + timedelta(hours=1)
        db.session.get(Assignment, family['other']).is_active = False
        db.session.get(Submission, family['submission']).status = 'ASSIGNED'
        db.session.commit()
        set_user_notification_preference(102, 'student', 'assignment_deadline_1h', True)
        assert produce_deadline_reminders() == {'ok': True, 'sent': 1}
        row = TelegramDelivery.query.filter_by(kind='assignment_deadline_1h').one()
        row.status = 'processing'
        db.session.commit()
        assert deliver_one(row.delivery_id)['status'] == 'deferred_quiet_hours'
        assert row.status == 'retry'
        assert row.next_attempt_at.replace(tzinfo=timezone.utc) == release.replace(tzinfo=timezone.utc)
        assert produce_deadline_reminders()['sent'] == 0


def test_student_thirty_minute_reminder_honors_opt_out_and_rescheduling(app, family, session_redis):
    from app.models import Lesson, TelegramDelivery
    from app.tasks.telegram_lesson_reminders import send_lesson_30min_reminder
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.user_notify import set_user_notification_preference

    with app.app_context():
        lesson = Lesson(student_id=202, teacher_id=104, topic='Reminder', status='planned',
                        lesson_date=datetime.now(timezone.utc) + timedelta(minutes=30))
        db.session.add(lesson)
        db.session.commit()
        set_user_notification_preference(102, 'student', 'lesson_reminder_30', False)
        assert not send_lesson_30min_reminder(lesson)
        set_user_notification_preference(102, 'student', 'lesson_reminder_30', True)
        assert send_lesson_30min_reminder(lesson)
        assert not send_lesson_30min_reminder(lesson)
        row = TelegramDelivery.query.filter_by(kind='lesson_reminder_30').one()
        assert validate_delivery_freshness(row)[0]
        lesson.lesson_date += timedelta(hours=1)
        db.session.commit()
        assert not validate_delivery_freshness(row)[0]


def test_assignment_overdue_is_bounded_deduplicated_and_revalidated(app, family, monkeypatch):
    from app.models import TelegramDelivery
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.reminders import produce_assignment_overdue, reminder_allowed
    from app.telegram.user_notify import set_user_notification_preference

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        now = datetime.now(timezone.utc)
        work = db.session.get(Assignment, family['assignment'])
        sub = db.session.get(Submission, family['submission'])
        work.deadline, sub.status = now - timedelta(minutes=2), 'ASSIGNED'
        other = db.session.get(Assignment, family['other'])
        other.deadline = now - timedelta(hours=1)
        db.session.commit()
        assert produce_assignment_overdue(now) == 1
        assert produce_assignment_overdue(now) == 0
        delivery = TelegramDelivery.query.filter_by(kind='assignment_overdue').one()
        meta = delivery.payload['meta']
        assert delivery.user_id == 102 and meta['submission_id'] == sub.submission_id
        assert validate_delivery_freshness(delivery) == (True, None)
        assert not reminder_allowed(103, 'assignment_overdue', meta, now=now)
        assert not reminder_allowed(102, 'assignment_overdue', {**meta, 'assignment_id': other.assignment_id}, now=now)
        sub.status = 'SUBMITTED'
        db.session.commit()
        assert validate_delivery_freshness(delivery) == (False, 'reminder_scope_changed')
        sub.status = 'ASSIGNED'
        work.deadline = now - timedelta(minutes=1)
        db.session.commit()
        assert not reminder_allowed(102, 'assignment_overdue', meta, now=now)
        assert produce_assignment_overdue(now) == 1
        assert produce_assignment_overdue(now + timedelta(minutes=16)) == 0
        set_user_notification_preference(102, 'student', 'assignment_overdue', False)
        work.deadline = now - timedelta(seconds=30)
        db.session.commit()
        assert produce_assignment_overdue(now) == 0


def test_sandbox_workspace_reminders_scope_and_revalidate(app, family, monkeypatch):
    from app.models import Lesson, TelegramDelivery
    from app.tasks.telegram_workspace_reminders import workspace_reminders_task
    from app.telegram.reminders import produce_assignment_overdue, reminder_allowed
    from app.telegram.user_notify import set_user_notification_preference

    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        now = datetime.now(timezone.utc)
        for uid, suffix in ((102, 'student'), (104, 'teacher')):
            user = db.session.get(User, uid)
            user.is_qa_pool = True
            user.username = 'oristera-telegram-qa-' + suffix
        qa_work = db.session.get(Assignment, family['assignment'])
        qa_work.deadline = now + timedelta(minutes=59)
        db.session.get(Submission, family['submission']).status = 'ASSIGNED'
        foreign_work = db.session.get(Assignment, family['other'])
        foreign_work.deadline = now + timedelta(minutes=59)
        foreign_sub = Submission(assignment_id=foreign_work.assignment_id, student_id=202, status='ASSIGNED')
        qa_lesson = Lesson(student_id=202, teacher_id=104, topic='QA', status='planned',
                           lesson_date=now + timedelta(minutes=29, seconds=30))
        foreign_lesson = Lesson(student_id=202, teacher_id=105, topic='Foreign', status='planned',
                                lesson_date=now + timedelta(minutes=29, seconds=30))
        db.session.add_all([foreign_sub, qa_lesson, foreign_lesson])
        db.session.commit()
        set_user_notification_preference(102, 'student', 'assignment_deadline_1h', True)
        result = workspace_reminders_task.run()
        assert result == {'queued': 1, 'personal_tasks_queued': 0, 'overdue_queued': 0, 'deadlines_queued': 1}
        assert workspace_reminders_task.run() == {
            'queued': 0, 'personal_tasks_queued': 0, 'overdue_queued': 0, 'deadlines_queued': 0}
        rows = TelegramDelivery.query.filter_by(user_id=102).all()
        assert {r.kind for r in rows} == {'lesson_reminder_30', 'assignment_deadline_1h'}
        metas = {r.kind: r.payload['meta'] for r in rows}
        assert all(reminder_allowed(102, kind, meta) for kind, meta in metas.items())
        assert not reminder_allowed(102, 'lesson_reminder_30',
                                    {**metas['lesson_reminder_30'], 'lesson_id': foreign_lesson.lesson_id})
        assert not reminder_allowed(102, 'assignment_deadline_1h',
                                    {**metas['assignment_deadline_1h'], 'submission_id': foreign_sub.submission_id})
        qa_lesson.teacher_id = 105
        qa_work.created_by_id = 105
        db.session.commit()
        assert not any(reminder_allowed(102, kind, meta) for kind, meta in metas.items())
        set_user_notification_preference(102, 'student', 'lesson_reminder_30', False)
        assert workspace_reminders_task.run() == {
            'queued': 0, 'personal_tasks_queued': 0, 'overdue_queued': 0, 'deadlines_queued': 0}
        qa_work.created_by_id = 104
        qa_work.deadline = foreign_work.deadline = now - timedelta(minutes=2)
        db.session.commit()
        assert produce_assignment_overdue(now) == 1
        overdue = TelegramDelivery.query.filter_by(user_id=102, kind='assignment_overdue').one()
        overdue_meta = overdue.payload['meta']
        assert not reminder_allowed(102, 'assignment_overdue', {**overdue_meta,
            'submission_id': foreign_sub.submission_id, 'assignment_id': foreign_work.assignment_id}, now=now)
        qa_work.created_by_id = 105
        db.session.commit()
        assert not reminder_allowed(102, 'assignment_overdue', overdue_meta, now=now)


def test_personal_deadline_reminders_are_opt_in_scoped_and_revocable(app, family, monkeypatch):
    from app.models import TelegramDelivery
    from app.timespace.models import PersonalTask
    from app.telegram.delivery import validate_delivery_freshness
    from app.telegram.reminders import produce_personal_task_reminders
    from app.telegram.user_notify import set_user_notification_preference

    monkeypatch.setenv('ENVIRONMENT', 'sandbox')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('BOOSTUDY_TIMESPACE_PERSONAL_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_MINI_APP_URL', 'https://sandbox.boostudy.ru/tg-app')
    with app.app_context():
        now = datetime.now(timezone.utc) + timedelta(minutes=1)
        student = db.session.get(User, 102)
        student.is_qa_pool, student.username = True, 'oristera-telegram-qa-student'
        tasks = [PersonalTask(owner_user_id=uid, title='Private task', timezone_name='Europe/Moscow',
                              deadline_at=now - timedelta(seconds=30),
                              created_at=now - timedelta(minutes=2)) for uid in (102, 103)]
        db.session.add_all(tasks)
        db.session.commit()
        assert produce_personal_task_reminders(now) == 0
        for uid in (102, 103):
            set_user_notification_preference(uid, 'student', 'personal_task_due', True)
        assert produce_personal_task_reminders(now) == 1
        assert produce_personal_task_reminders(now) == 0
        row = TelegramDelivery.query.filter_by(kind='personal_task_due').one()
        assert row.user_id == 102 and validate_delivery_freshness(row)[0]
        assert 'task_id=' in row.payload['reply_markup']['inline_keyboard'][0][0]['web_app']['url']
        tasks[0].deadline_at += timedelta(seconds=10)
        db.session.commit()
        assert not validate_delivery_freshness(row)[0]
        assert produce_personal_task_reminders(now) == 1
        latest = TelegramDelivery.query.filter_by(kind='personal_task_due', user_id=102).all()
        current = next(r for r in latest if validate_delivery_freshness(r)[0])
        set_user_notification_preference(102, 'student', 'personal_task_due', False)
        assert not validate_delivery_freshness(current)[0]
        set_user_notification_preference(102, 'student', 'personal_task_due', True)
        tasks[0].status = 'completed'
        db.session.commit()
        assert not validate_delivery_freshness(current)[0]


@pytest.mark.parametrize(('legacy_flag', 'legacy_preference'), [(True, None), (False, True)])
def test_legacy_student_digest_uses_workspace_schedule_without_duplicates(app, family, monkeypatch,
                                                                         legacy_flag, legacy_preference):
    from app.models import TelegramDelivery
    from app.telegram.digests import digest_allowed, preferences, produce_digests, set_preference
    from app.tasks.telegram_daily_digest import telegram_daily_digest_task
    from core.db_models import UserNotificationPreference

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    monkeypatch.setenv('TELEGRAM_DAILY_DIGEST_DISABLED', '0')
    with app.app_context():
        user = db.session.get(User, 102)
        user.timezone_iana = 'America/New_York'
        profile = UserProfile.query.filter_by(user_id=102).one()
        profile.tg_notify_daily_digest = legacy_flag
        profile.tg_quiet_hours_start = profile.tg_quiet_hours_end = None
        if legacy_preference is not None:
            db.session.add(UserNotificationPreference(user_id=102, role='student', event_kind='daily_digest',
                                                     is_enabled=legacy_preference))
        db.session.commit()
        now = datetime(2026, 12, 19, 13, tzinfo=timezone.utc)
        assert preferences(user, 'student')[0]['enabled'] is True
        assert produce_digests(now - timedelta(hours=1)) == 0
        assert produce_digests(now) == 1
        assert produce_digests(now) == 0
        assert produce_digests(now + timedelta(days=1)) == 0
        delivery = TelegramDelivery.query.filter_by(user_id=102, kind='workspace_digest').one()
        assert delivery.dedupe_key == 'telegram:daily-digest:102:2026-12-19'
        meta = delivery.payload['meta']
        assert digest_allowed(102, meta)
        monkeypatch.setenv('TELEGRAM_DAILY_DIGEST_DISABLED', '1')
        assert not digest_allowed(102, meta)
        assert produce_digests(now + timedelta(days=2)) == 0
        monkeypatch.setenv('TELEGRAM_DAILY_DIGEST_DISABLED', '0')
        assert telegram_daily_digest_task.run() == {'ok': True, 'sent': 0}
        if legacy_preference is None:
            db.session.add(UserNotificationPreference(user_id=102, role='student', event_kind='daily_digest',
                                                     is_enabled=False))
        else:
            UserNotificationPreference.query.filter_by(user_id=102, role='student', event_kind='daily_digest').one().is_enabled = False
        db.session.commit()
        assert not digest_allowed(102, meta)
        set_preference(user, 'student', {'period': 'morning', 'time': '08:00', 'weekday': 0, 'enabled': False})
        assert preferences(user, 'student')[0]['enabled'] is False
        assert produce_digests(now + timedelta(days=1)) == 0
        set_preference(user, 'student', {'period': 'morning', 'time': '08:00', 'weekday': 0, 'enabled': True})
        monkeypatch.setenv('TELEGRAM_DAILY_DIGEST_DISABLED', '1')
        assert produce_digests(now + timedelta(days=1)) == 1


def test_workspace_digest_respects_already_queued_legacy_delivery(app, family, monkeypatch):
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.digests import produce_digests

    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        user = db.session.get(User, 102)
        user.timezone_iana = 'America/New_York'
        profile = UserProfile.query.filter_by(user_id=102).one()
        profile.tg_notify_daily_digest = True
        profile.tg_quiet_hours_start = profile.tg_quiet_hours_end = None
        db.session.commit()
        enqueue_delivery(102, 'Synthetic legacy digest', kind='daily_digest',
                         dedupe_key='telegram:daily-digest:102:2026-12-19')
        db.session.commit()
        assert produce_digests(datetime(2026, 12, 19, 13, tzinfo=timezone.utc)) == 0


def test_workspace_beat_owns_deadline_schedule_only_when_enabled(app, monkeypatch):
    from celery_app import make_celery

    monkeypatch.setenv('ENVIRONMENT', 'local')
    monkeypatch.setenv('TELEGRAM_LESSON_REMINDERS_DISABLED', '0')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    schedule = make_celery(app).conf.beat_schedule
    tasks = {entry['task'] for entry in schedule.values()}
    assert 'app.tasks.telegram_workspace_reminders.workspace_reminders_task' in tasks
    assert 'app.tasks.telegram_deadlines.telegram_deadline_reminders_task' not in tasks
    assert 'app.tasks.telegram_daily_digest.telegram_daily_digest_task' not in tasks
    assert 'app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task' not in tasks
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '0')
    tasks = {entry['task'] for entry in make_celery(app).conf.beat_schedule.values()}
    assert 'app.tasks.telegram_deadlines.telegram_deadline_reminders_task' in tasks
    assert 'app.tasks.telegram_daily_digest.telegram_daily_digest_task' in tasks
    assert 'app.tasks.telegram_lesson_reminders.telegram_lesson_reminders_task' in tasks


def test_workspace_tasks_execute_on_isolated_celery_worker(app, family, monkeypatch):
    import os
    from urllib.parse import parse_qs, urlsplit

    if os.environ.get('TELEGRAM_QA_LIVE_CELERY') != '1':
        pytest.skip('Requires the disposable PostgreSQL and Redis qualification runner')
    database = urlsplit(os.environ.get('DATABASE_URL', ''))
    socket = parse_qs(database.query).get('host', [''])[0]
    assert database.scheme == 'postgresql+psycopg2' and not database.netloc
    assert database.path == '/telegram_test' and socket.startswith('/tmp/telegram-pg-')
    assert os.environ.get('TELEGRAM_DELIVERY_DISABLED') == '1'
    assert shutil.which('redis-server')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')

    from celery import Celery
    from celery.contrib.testing.worker import start_worker
    from celery_app import celery
    from app.models import Lesson, TelegramDelivery
    from app.telegram.digests import set_preference
    from app.telegram.user_notify import set_user_notification_preference
    from zoneinfo import ZoneInfo

    with app.app_context():
        now = datetime.now(timezone.utc)
        profile = UserProfile.query.filter_by(user_id=101).one()
        profile.timezone = 'Europe/Moscow'
        profile.tg_quiet_hours_start = profile.tg_quiet_hours_end = None
        db.session.get(Student, 202).mentor_id = 104
        db.session.add(Lesson(student_id=202, teacher_id=104, topic='QA reminder', status='planned',
                              lesson_date=now + timedelta(minutes=59, seconds=30)))
        db.session.get(Assignment, family['assignment']).deadline = now + timedelta(minutes=59)
        db.session.get(Submission, family['submission']).status = 'ASSIGNED'
        overdue = Assignment(title='QA overdue', assignment_type='homework', created_by_id=104,
                             deadline=now - timedelta(minutes=2))
        db.session.add(overdue)
        db.session.flush()
        db.session.add(Submission(assignment_id=overdue.assignment_id, student_id=202, status='ASSIGNED'))
        db.session.commit()
        set_preference(db.session.get(User, 101), 'parent', {
            'period': 'morning', 'time': now.astimezone(ZoneInfo('Europe/Moscow')).strftime('%H:%M'),
            'weekday': 0, 'enabled': True})
        set_user_notification_preference(102, 'student', 'lesson_reminder_60', True)
        set_user_notification_preference(102, 'student', 'assignment_deadline_1h', True)

    with tempfile.TemporaryDirectory(prefix='telegram-worker-', dir='/tmp') as tmp:
        path = str(Path(tmp) / 'redis.sock')
        process = subprocess.Popen(['redis-server', '--port', '0', '--unixsocket', path, '--unixsocketperm', '700',
                                    '--save', '', '--appendonly', 'no'], stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, env={'PATH': os.environ['PATH']})
        try:
            deadline = time.monotonic() + 10
            while not Path(path).exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert Path(path).exists()
            url = 'redis+socket://' + path + '?virtual_host=0'
            original = {key: celery.conf.get(key) for key in ('broker_url', 'task_always_eager', 'task_ignore_result')}
            try:
                celery.conf.update(broker_url=url, task_always_eager=False, task_ignore_result=True)
                client = Celery('telegram-qa', broker=url)
                with start_worker(celery, pool='solo', concurrency=1, perform_ping_check=False,
                                  loglevel='ERROR', shutdown_timeout=15):
                    for task in ('app.tasks.telegram_workspace_digest.workspace_digest_task',
                                 'app.tasks.telegram_workspace_reminders.workspace_reminders_task'):
                        client.send_task(task, ignore_result=True)
                    deadline = time.monotonic() + 15
                    while time.monotonic() < deadline:
                        with app.app_context():
                            kinds = {row.kind for row in TelegramDelivery.query.all()}
                        if {'workspace_digest', 'lesson_reminder_60', 'assignment_deadline_1h', 'assignment_overdue'} <= kinds:
                            break
                        time.sleep(0.1)
                    assert {'workspace_digest', 'lesson_reminder_60', 'assignment_deadline_1h', 'assignment_overdue'} <= kinds
            finally:
                celery.conf.update(**original)
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_product_ux_webapp_button_and_mounted_session(app, family, session_redis, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    from app.telegram.v3.screens.workspace import _app_button

    monkeypatch.setenv('TELEGRAM_MINI_APP_URL', 'https://example.test/qa/tg-app/')
    monkeypatch.setenv('TELEGRAM_ECOSYSTEM_V1_ENABLED', '1')
    with app.app_context():
        button = _app_button('teacher', 'schedule')
        url = urlsplit(button.web_app.url)
        assert url.path == '/qa/tg-app/'
        assert parse_qs(url.query) == {'context': ['teacher'], 'section': ['schedule']}
        client = app.test_client()
        for path in ('/tg-app', '/tg-app/'):
            response = client.get(path, environ_overrides={'SCRIPT_NAME': '/qa'})
            assert response.status_code == 200
            assert b'content="/qa/tg-app/api/"' in response.data
        bad = client.post('/tg-app/api/session', json={'init_data': 'invalid'})
        assert bad.status_code in {401, 403}
        good = client.post('/tg-app/api/session', json={'init_data': init_data(10104, nonce='ux')})
        assert good.status_code == 200
        result = client.post('/tg-app/api/workspace', json={'context': 'teacher', 'section': 'home'},
                             headers={'Authorization': 'Bearer ' + good.json['token']})
        assert result.status_code == 200
        assert result.json['dashboard']['primary']


def test_product_ux_parent_summary_respects_child_access(app, family):
    from app.telegram.workspace import WorkspaceError, workspace_read

    with app.app_context():
        parent = db.session.get(User, 101)
        full = workspace_read(parent, 'parent', 'home', {'child_id': 202})['dashboard']
        limited = workspace_read(parent, 'parent', 'home', {'child_id': 203})['dashboard']
        assert full['child_id'] == 202
        assert limited['child_id'] == 203
        assert any(f['section'] == 'schedule' for f in limited['facts'])
        assert not any(f['section'] in {'progress', 'homework', 'finance'} for f in limited['facts'])
        assert not any(b['section'] == 'family_comments' for b in limited['blocks'])
        with pytest.raises(WorkspaceError, match='child_not_found'):
            workspace_read(parent, 'parent', 'home', {'child_id': 999})


def test_product_ux_home_and_lists_use_scoped_data(app, family):
    from app.telegram.workspace import workspace_read

    with app.app_context():
        teacher, student = db.session.get(User, 104), db.session.get(User, 102)
        db.session.get(Student, 202).mentor_id = teacher.id
        assignment = Assignment(title='Следующая работа', created_by_id=teacher.id,
                                assignment_type='homework', deadline=datetime.now(timezone.utc) + timedelta(days=1))
        db.session.add(assignment)
        db.session.flush()
        db.session.add(Submission(assignment_id=assignment.assignment_id, student_id=202, status='ASSIGNED'))
        db.session.commit()
        student_view = workspace_read(student, 'student', 'home', {})
        assert 'delivery_history' not in student_view['sections']
        assert 'delivery_history' not in workspace_read(db.session.get(User, 101), 'parent', 'home', {})['sections']
        home = student_view['dashboard']
        assert home['primary']['section'] == 'homework'
        assert home['primary']['item']['id'] == assignment.assignment_id
        assert 'delivery_history' not in home['menu'] + home['more']
        assert len(home['menu']) <= 5
        items = workspace_read(student, 'student', 'homework', {'status': 'active', 'page_size': 1})
        assert items['items'][0]['total_tasks'] == 0
        assert items['items'][0]['completed_tasks'] == 0
        teacher_home = workspace_read(teacher, 'teacher', 'home', {})['dashboard']
        assert any(f['label'] == 'Занятий сегодня' for f in teacher_home['facts'])
        students = workspace_read(teacher, 'teacher', 'students', {})['items']
        assert students[0]['active_assignments'] >= 1


def test_product_ux_bot_details_format_status_and_deadline(app, family, session_redis, monkeypatch):
    import asyncio
    from app.telegram.v3.screens import workspace as bot

    render = AsyncMock()
    monkeypatch.setattr(bot, 'render_screen', render)
    monkeypatch.setattr(bot, 'get_mini_app_url', lambda: '')
    with app.app_context():
        student = db.session.get(User, 102)
        token = bot._put(student, 'student', {'section': 'homework', 'page': 1, 'page_size': 6,
            'search': '', 'period': 'week', 'status': 'all', 'item_id': family['assignment'],
            'submission_id': family['submission']})
        asyncio.run(bot.show_item(None, student, 'student', token))
        text = render.await_args.args[1]
        assert 'Проверено' in text and 'До ' in text
        assert 'GRADED' not in text and 'T' not in text.split('До ')[1].split(' ')[0]


def test_premium_support_public_replies_are_private_by_default_and_scoped(app, family):
    from core.db_models import PlatformSupportComment
    from app.telegram.workspace import WorkspaceError, workspace_command, workspace_read

    def payload(key, **data):
        return {**data, 'confirmed': True, 'idempotency_key': 'support-test-' + key}

    with app.app_context():
        admin = User(id=106, username='qa-admin', role='admin', is_active=True)
        db.session.add(admin)
        db.session.commit()
        student, other = db.session.get(User, 102), db.session.get(User, 103)
        create = payload('create-12345678', category='lesson', text='Не открывается комната занятия')
        result = workspace_command(student, 'student', 'support.create', create)
        rid = result['id']
        assert workspace_command(student, 'student', 'support.create', create)['replay']
        assert workspace_read(student, 'student', 'support', {})['items'][0]['id'] == rid
        assert not workspace_read(other, 'student', 'support', {})['items']
        with pytest.raises(WorkspaceError, match='operation_not_found'):
            workspace_read(other, 'student', 'support_detail', {'id': rid})
        db.session.add(PlatformSupportComment(report_id=rid, author_user_id=admin.id, body='Private note'))
        db.session.commit()
        assert not workspace_read(student, 'student', 'support_detail', {'id': rid})['replies']
        reply = payload('reply-123456789', id=rid, text='Проверьте доступ к комнате занятия.')
        with pytest.raises(WorkspaceError, match='operation_forbidden'):
            workspace_command(student, 'student', 'support.reply', reply)
        workspace_command(admin, 'admin', 'support.reply', reply)
        detail = workspace_read(student, 'student', 'support_detail', {'id': rid})
        assert detail['status'] == 'in_progress'
        assert [r['body'] for r in detail['replies']] == ['Проверьте доступ к комнате занятия.']
        assert detail['replies'][0]['from_support']
        with pytest.raises(WorkspaceError, match='operation_not_found'):
            workspace_command(other, 'student', 'support.followup',
                              payload('other-123456789', id=rid, text='Чужое сообщение в обращении'))
        workspace_command(student, 'student', 'support.followup',
                          payload('follow-12345678', id=rid, text='Теперь комната открывается.'))
        assert len(workspace_read(student, 'student', 'support_detail', {'id': rid})['replies']) == 2


def test_premium_support_bot_status_requires_reason_and_confirmation(app, family, session_redis, monkeypatch):
    import asyncio
    from app.models import PlatformBugReport
    from app.telegram.v3.screens import support as bot
    from app.telegram.workspace import workspace_command

    render = AsyncMock()
    monkeypatch.setattr(bot, 'render_screen', render)
    telegram = SimpleNamespace(delete_message=AsyncMock())
    message = SimpleNamespace(text='Проблема проверена и решена', message_id=1, reply_text=AsyncMock())
    update = SimpleNamespace(effective_message=message, effective_chat=SimpleNamespace(id=10106),
                             get_bot=lambda: telegram)
    with app.app_context():
        admin = User(id=106, username='qa-admin', role='admin', is_active=True)
        db.session.add(admin); db.session.commit()
        student = db.session.get(User, 102)
        rid = workspace_command(student, 'student', 'support.create', {
            'category': 'lesson', 'text': 'Не открывается занятие', 'confirmed': True,
            'idempotency_key': 'support-create-bot-test-1234'})['id']
        asyncio.run(bot.handle(update, admin, 'admin', 'supstatus', [str(rid)]))
        asyncio.run(bot.handle(update, admin, 'admin', 'supstatuspick', [str(rid), 'resolved']))
        assert asyncio.run(bot.handle_input(update, admin))
        keyboard = render.await_args.args[2].inline_keyboard
        token = keyboard[0][0].callback_data.rsplit(':', 1)[1]
        assert db.session.get(PlatformBugReport, rid).status == 'new'
        asyncio.run(bot.handle(update, admin, 'admin', 'supsend', [token]))
        assert db.session.get(PlatformBugReport, rid).status == 'resolved'


@pytest.mark.parametrize('command', ['start', 'menu'])
def test_premium_bot_commands_render_and_navigation_works(app, family, session_redis, monkeypatch, command):
    import asyncio
    from app.telegram.v3 import navigation as nav, router

    telegram = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=42)),
                               edit_message_text=AsyncMock(), delete_message=AsyncMock())
    message = SimpleNamespace(text='/' + command, message_id=1)
    chat = SimpleNamespace(id=10102, type='private')
    update = SimpleNamespace(effective_chat=chat, effective_user=SimpleNamespace(id=10102),
                             effective_message=message, message=message, callback_query=None,
                             get_bot=lambda: telegram)
    context = SimpleNamespace(args=[], user_data={})
    with app.app_context():
        student = db.session.get(User, 102)
        monkeypatch.setattr(router, 'resolve_user_identity', lambda _: (student, None))
        nav.save_state(chat.id, 41, [nav.HOME])
        asyncio.run(getattr(router, 'handle_' + command + '_command')(update, context))
        assert telegram.send_message.await_count == 1
        telegram.edit_message_text.assert_not_awaited()
        telegram.delete_message.assert_awaited_once_with(chat_id=chat.id, message_id=41)
        assert nav.get_state(chat.id)['message_id'] == 42
        assert router.check_domain_access(student, 'work')
        assert not router.check_domain_access(student, 'adm')


def test_premium_bot_callback_opens_section_without_local_import_errors(app, family, session_redis, monkeypatch):
    import asyncio
    from app.telegram.v3 import navigation as nav, router
    from app.telegram.v3.screens import lesson_note, work_answers

    telegram = SimpleNamespace(edit_message_text=AsyncMock(), send_message=AsyncMock(),
                               delete_message=AsyncMock())
    query = SimpleNamespace(data='v3:work:more', message=SimpleNamespace(message_id=42), answer=AsyncMock())
    chat = SimpleNamespace(id=10102, type='private')
    update = SimpleNamespace(effective_chat=chat, effective_user=SimpleNamespace(id=10102),
                             effective_message=query.message, callback_query=query, get_bot=lambda: telegram)
    monkeypatch.setattr(nav, 'get_state', lambda _: {'message_id': 42, 'stack': [nav.HOME]})
    monkeypatch.setattr(nav, 'acquire', lambda _: 'test')
    monkeypatch.setattr(nav, 'release', lambda *args: None)
    monkeypatch.setattr(nav, 'save_state', lambda *args: None)
    monkeypatch.setattr(work_answers, 'clear_input', lambda *_: None)
    monkeypatch.setattr(lesson_note, 'clear_draft', lambda *_: None)
    with app.app_context():
        student = db.session.get(User, 102)
        monkeypatch.setattr(router, 'resolve_user_identity', lambda _: (student, None))
        asyncio.run(router.handle_v3_callback(update, SimpleNamespace(user_data={})))
        assert telegram.edit_message_text.await_count == 1
