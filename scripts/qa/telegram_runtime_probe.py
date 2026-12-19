"""Private subprocess probe for qualify_telegram_runtime.py. No network connections."""
import argparse
import asyncio
import hashlib
import hmac
import io
import json
import logging
import os
import socket
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo


def isolate():
    tmp = Path(os.environ.get('ORISTERA_TELEGRAM_QUAL_TMP', ''))
    database = urlsplit(os.environ.get('DATABASE_URL', ''))
    redis = urlsplit(os.environ.get('REDIS_URL', ''))
    brokers = [urlsplit(os.environ.get(name, '')) for name in ('CELERY_BROKER_URL', 'CELERY_RESULT_BACKEND')]
    if (not tmp.is_absolute() or not str(tmp).startswith('/tmp/telegram-qual-')
            or database.scheme != 'postgresql+psycopg2' or database.netloc
            or database.path not in {'/telegram_qualification_test', '/boostudy_sandbox'}
            or parse_qs(database.query) != {'host': [str(tmp)]}
            or redis.scheme != 'unix' or redis.netloc or redis.path != str(tmp / 'redis.sock')
            or any(url.scheme != 'redis+socket' or url.netloc or url.path != str(tmp / 'redis.sock')
                   or parse_qs(url.query) != {'virtual_host': [str(index)]}
                   for index, url in enumerate(brokers, 1))
            or os.environ.get('ENVIRONMENT') != 'local'
            or os.environ.get('TELEGRAM_DELIVERY_DISABLED') != '1'
            or os.environ.get('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP') != '1'):
        raise RuntimeError('Refusing to run outside the disposable qualification environment')
    original_connect, original_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def connect(sock, address):
        if sock.family != socket.AF_UNIX:
            raise OSError('Qualification permits Unix sockets only')
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if sock.family != socket.AF_UNIX:
            raise OSError('Qualification permits Unix sockets only')
        return original_connect_ex(sock, address)

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    import dotenv
    dotenv.load_dotenv = lambda *args, **kwargs: False
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, os.getcwd())


def proof(uid, nonce=''):
    values = {'auth_date': str(int(time.time())), 'query_id': 'qualification-' + str(uid) + nonce,
              'user': json.dumps({'id': 10000 + uid}, separators=(',', ':'))}
    check = '\n'.join(f'{key}={value}' for key, value in sorted(values.items()))
    secret = hmac.new(b'WebAppData', b'synthetic-telegram-token', hashlib.sha256).digest()
    values['hash'] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(values)


def bot_navigation():
    """Exercise the real router and Redis navigation using a local transport."""
    from app.telegram.v3.router import handle_menu_command, handle_text_message, handle_v3_callback
    from app.telegram.v3.navigation import get_state

    class Transport:
        def __init__(self):
            self.messages, self.deleted, self.next_id = {}, [], 1

        async def send_message(self, chat_id, **kwargs):
            mid = self.next_id
            self.next_id += 1
            self.messages[chat_id, mid] = kwargs
            return SimpleNamespace(message_id=mid)

        async def edit_message_text(self, chat_id, message_id, **kwargs):
            if (chat_id, message_id) not in self.messages:
                raise RuntimeError('Attempted to edit an unknown message')
            self.messages[chat_id, message_id] = kwargs

        async def delete_message(self, chat_id, message_id):
            del self.messages[chat_id, message_id]
            self.deleted.append((chat_id, message_id))

    class Query:
        def __init__(self, data, mid):
            self.data, self.message, self.answers = data, SimpleNamespace(message_id=mid), []

        async def answer(self, text=None, **kwargs):
            self.answers.append(text)

    transport = Transport()
    context = SimpleNamespace(user_data={})

    def update(chat_id, query=None):
        return SimpleNamespace(effective_chat=SimpleNamespace(id=chat_id, type='private'),
            effective_user=SimpleNamespace(id=chat_id), callback_query=query,
            effective_message=SimpleNamespace(text='/menu', message_id=query.message.message_id if query else 0),
            get_bot=lambda: transport)

    async def exercise():
        chat = 10102
        await handle_menu_command(update(chat), context)
        main_id = get_state(chat)['message_id']
        main = transport.messages[chat, main_id]
        routes = [button.callback_data for row in main['reply_markup'].inline_keyboard for button in row
                  if button.callback_data]
        if 'v3:work:list:schedule:1' not in routes:
            raise RuntimeError('Student menu did not offer schedule')
        await handle_v3_callback(update(chat, Query('v3:work:list:schedule:1', main_id)), context)
        if len(get_state(chat)['stack']) != 2 or (chat, main_id) not in transport.messages:
            raise RuntimeError('Schedule navigation did not reuse the active message')
        await handle_v3_callback(update(chat, Query('v3:nav:back', main_id)), context)
        if get_state(chat)['stack'] != ['v3:nav:home']:
            raise RuntimeError('Back did not restore the home screen')
        await handle_v3_callback(update(chat, Query('v3:nav:guide', main_id)), context)
        card_id = max(mid for cid, mid in transport.messages if cid == chat)
        card = transport.messages[chat, card_id]
        hide = card['reply_markup'].inline_keyboard[-1][0].callback_data
        foreign = Query(hide, card_id)
        await handle_v3_callback(update(10106, foreign), context)
        if not foreign.answers or not (chat, card_id) in transport.messages or transport.deleted:
            raise RuntimeError('Temporary card accepted a different chat')
        await handle_v3_callback(update(chat, Query(hide, card_id)), context)
        if transport.deleted != [(chat, card_id)] or (chat, main_id) not in transport.messages:
            raise RuntimeError('Hiding a card affected the active screen')
        stale = Query('v3:work:list:schedule:1', card_id)
        await handle_v3_callback(update(chat, stale), context)
        if not stale.answers or get_state(chat)['stack'] != ['v3:nav:home']:
            raise RuntimeError('Stale callback changed navigation')

        teacher_chat = 10101
        await handle_menu_command(update(teacher_chat), context)
        teacher_mid = get_state(teacher_chat)['message_id']

        def route_with_prefix(prefix):
            markup = transport.messages[teacher_chat, teacher_mid]['reply_markup']
            return next((button.callback_data for row in markup.inline_keyboard for button in row
                         if button.callback_data and button.callback_data.startswith(prefix)), None)

        async def click(route):
            if not route:
                raise RuntimeError('Expected teacher action was not offered')
            await handle_v3_callback(update(teacher_chat, Query(route, teacher_mid)), context)

        await click(route_with_prefix('v3:work:list:schedule:1'))
        markup = transport.messages[teacher_chat, teacher_mid]['reply_markup']
        lesson = next((button.callback_data for row in markup.inline_keyboard for button in row
                       if button.text == 'QA bot lesson'), None)
        await click(lesson)
        await click(route_with_prefix('v3:work:confirm:'))
        await click(route_with_prefix('v3:work:do:'))
        await click(route_with_prefix('v3:work:list:students:1'))
        markup = transport.messages[teacher_chat, teacher_mid]['reply_markup']
        student = next((button.callback_data for row in markup.inline_keyboard for button in row
                        if button.text == 'QA child'), None)
        await click(student)
        await click(route_with_prefix('v3:work:familywrite:'))
        message = update(teacher_chat)
        message.effective_message.text = 'QA bot family comment'
        await handle_text_message(message, context)
        await click(route_with_prefix('v3:work:do:'))
        from app.family_comments import FamilyLearningComment
        if not FamilyLearningComment.query.filter_by(body='QA bot family comment', student_id=201).one_or_none():
            raise RuntimeError('Bot family comment was not published')

    asyncio.run(exercise())


def web(mode):
    from app import create_app, db
    from app.models import User
    app = create_app({'TESTING': True, 'WTF_CSRF_ENABLED': False,
                      'SCHEMA_CONTRACT_READINESS_CACHE_SECONDS': 0})
    with app.test_client() as client:
        ready = client.get('/ready')
        if ready.status_code != 200 or not all(ready.json['checks'].values()):
            raise RuntimeError('Readiness checks failed: ' + json.dumps(ready.json.get('checks', {})))
        if mode == 'rollback-ready':
            return {'ready': True}
        if mode == 'rollback':
            from app.models import Answer, Assignment, Lesson, Submission
            with app.app_context():
                assignment = Assignment.query.filter_by(title='QA homework').one()
                submission = Submission.query.filter_by(assignment_id=assignment.assignment_id, student_id=201).one()
                if (db.session.get(User, 101) is None or submission.percentage != 80
                        or not Answer.query.filter_by(submission_id=submission.submission_id, score=4).one_or_none()
                        or not Lesson.query.filter_by(topic='QA cancelled lesson', status='cancelled').one_or_none()):
                    raise RuntimeError('Rollback could not read the completed platform changes')
            return {'ready': True, 'existing_account': True, 'platform_changes': True}

        from app.models import (Assignment, AssignmentTask, AuditLog, ExamSkill, FamilyTie, Lesson, LessonOutcome,
                                PlatformBugReport, Student, StudentSkill, Submission, TaskReview, Tasks, UserProfile)
        from app.telegram.digests import set_preference
        from app.telegram.user_notify import set_user_notification_preference
        from app.utils.timezone import format_utc_iso_z, local_week_bounds_utc
        from werkzeug.security import generate_password_hash
        password_hash = generate_password_hash('synthetic-qualification-only')
        app.config['ANSWER_ATTACHMENTS_ROOT'] = str(Path(os.environ['ORISTERA_TELEGRAM_QUAL_TMP']) / 'attachments')
        with app.app_context():
            for uid, role in ((101, 'teacher'), (102, 'student'), (103, 'parent'),
                              (104, 'admin'), (105, 'creator'), (106, 'student')):
                db.session.add(User(id=uid, username=f'oristera-telegram-qa-{uid}', role=role, is_active=True,
                                    password_hash=password_hash, is_qa_pool=True, timezone_iana='Europe/Moscow'))
                db.session.flush()
                db.session.add(UserProfile(user_id=uid, first_name=f'QA {uid}', telegram_chat_id=10000 + uid))
            db.session.add_all([Student(student_id=201, user_id=102, mentor_id=101, name='QA child', is_active=True),
                                Student(student_id=202, user_id=106, mentor_id=101, name='QA child 2', is_active=True),
                                FamilyTie(parent_id=103, student_id=102, is_confirmed=True, access_level='full'),
                                FamilyTie(parent_id=103, student_id=106, is_confirmed=True, access_level='schedule_only')])
            db.session.flush()
            now = datetime.now(timezone.utc)
            skill = ExamSkill(title='QA weak skill', topic='QA topic', is_active=False)
            completed = Lesson(student_id=201, teacher_id=101, topic='QA completed lesson', status='completed',
                               lesson_date=now - timedelta(days=1), duration=60)
            db.session.add_all([skill, completed])
            db.session.flush()
            db.session.add_all([
                StudentSkill(student_id=201, skill_id=skill.skill_id, mastery_percent=40, state='learning',
                             last_checked_at=now),
                StudentSkill(student_id=202, skill_id=skill.skill_id, mastery_percent=20, state='learning',
                             last_checked_at=now),
                LessonOutcome(lesson_id=completed.lesson_id, covered=['QA topic'], teacher_note='Private QA note'),
            ])
            db.session.add(Lesson(student_id=201, teacher_id=101, topic='QA lesson', status='planned',
                                  lesson_date=now + timedelta(minutes=59, seconds=30), duration=60))
            cancelled = Lesson(student_id=201, teacher_id=101, topic='QA cancelled lesson', status='planned',
                               lesson_date=now + timedelta(days=2), duration=60)
            db.session.add(cancelled)
            _, week_end = local_week_bounds_utc(now.astimezone(ZoneInfo('Europe/Moscow')).date(), 'Europe/Moscow')
            bot_start = now + timedelta(seconds=30) if now + timedelta(seconds=30) < week_end else now - timedelta(seconds=30)
            bot_lesson = Lesson(student_id=201, teacher_id=101, topic='QA bot lesson', status='planned',
                                lesson_date=bot_start, duration=60)
            db.session.add(bot_lesson)
            task = Tasks(task_number=1, content_html='QA exercise', ingest_status='ready',
                         answer_spec={'type': 'long_answer'}, is_active=True)
            db.session.add(task)
            db.session.flush()
            assignment = Assignment(title='QA homework', created_by_id=101, assignment_type='homework',
                                    deadline=now + timedelta(days=2), hide_before_start=True)
            db.session.add(assignment)
            db.session.flush()
            link = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id,
                                  max_score=5, requires_manual_grading=True)
            submission = Submission(assignment_id=assignment.assignment_id, student_id=201, status='ASSIGNED')
            db.session.add_all([link, submission])
            report = PlatformBugReport(user_id=102, description='QA support', status='new')
            db.session.add(report)
            db.session.flush()
            report_id, bank_id, bot_lesson_id = report.id, task.task_id, bot_lesson.lesson_id
            db.session.commit()
            aid, sid, tid, lid = assignment.assignment_id, submission.submission_id, link.assignment_task_id, cancelled.lesson_id
            start = format_utc_iso_z(cancelled.lesson_date)
            set_preference(db.session.get(User, 103), 'parent', {'period': 'morning',
                'time': now.astimezone(ZoneInfo('Europe/Moscow')).strftime('%H:%M'), 'weekday': 0, 'enabled': True})
            set_user_notification_preference(102, 'student', 'lesson_reminder_60', True)
        sessions, proofs = {}, {}
        for uid, role in ((101, 'teacher'), (102, 'student'), (103, 'parent'), (104, 'admin'), (105, 'creator')):
            proofs[uid] = proof(uid)
            exchange = client.post('/tg-app/api/session', json={'init_data': proofs[uid]})
            if exchange.status_code != 200:
                raise RuntimeError(f'{role} session exchange failed ({exchange.status_code})')
            headers = {'Authorization': 'Bearer ' + exchange.json['token']}
            sessions[role] = headers
            result = client.post('/tg-app/api/workspace', headers=headers, json={'context': role, 'section': 'home'})
            if result.status_code != 200:
                raise RuntimeError(f'{role} workspace failed ({result.status_code})')
            if role == 'parent':
                denied = client.post('/tg-app/api/workspace', headers=headers,
                                     json={'context': role, 'section': 'homework', 'child_id': 202})
                if denied.status_code != 404:
                    raise RuntimeError('Parent scope was not enforced')
        if client.post('/tg-app/api/session', json={'init_data': proofs[101]}).status_code != 401:
            raise RuntimeError('Telegram proof replay was not rejected')

        for role in ('student', 'parent'):
            progress = client.post('/tg-app/api/workspace', headers=sessions[role],
                                   json={'context': role, 'section': 'progress'})
            if (progress.status_code != 200 or
                    [s['percent'] for s in progress.json['summary']['topics']['weak']] != [40] or
                    'Private QA note' in json.dumps(progress.json)):
                raise RuntimeError('Learning evidence scope failed')
        denied = client.post('/tg-app/api/workspace', headers=sessions['parent'],
                             json={'context': 'parent', 'section': 'progress', 'child_id': 202})
        if denied.status_code != 404:
            raise RuntimeError('Parent could read restricted learning evidence')

        def detail(role):
            return client.post('/tg-app/api/workspace', headers=sessions[role], json={
                'context': role, 'section': 'work_detail', 'assignment_id': aid, 'submission_id': sid,
                'student_id': 201})

        def command(role, action, data):
            result = client.post('/tg-app/api/workspace/command', headers=sessions[role],
                                 json={'context': role, 'action': action, 'data': data})
            if result.status_code != 200:
                raise RuntimeError(f'{action} failed ({result.status_code})')
            return result.json

        comment = {'student_id': 201, 'body': 'QA family comment', 'confirmed': True,
                   'idempotency_key': 'qa-family-comment-qualification-01'}
        published = command('teacher', 'family_comment.publish', comment)
        if not command('teacher', 'family_comment.publish', comment).get('replay'):
            raise RuntimeError('Family comment replay was not idempotent')
        family_view = client.post('/tg-app/api/workspace', headers=sessions['parent'],
                                  json={'context': 'parent', 'section': 'family_comments', 'child_id': 201})
        restricted = client.post('/tg-app/api/workspace', headers=sessions['parent'],
                                 json={'context': 'parent', 'section': 'family_comments', 'child_id': 202})
        if (family_view.status_code != 200 or family_view.json['items'][0]['subtitle'] != 'QA family comment'
                or restricted.status_code != 404):
            raise RuntimeError('Family comment visibility was not scoped')
        command('teacher', 'family_comment.revoke', {'id': published['id'], 'confirmed': True,
                'idempotency_key': 'qa-family-revoke-qualification-01'})
        family_view = client.post('/tg-app/api/workspace', headers=sessions['parent'],
                                  json={'context': 'parent', 'section': 'family_comments', 'child_id': 201})
        if family_view.status_code != 200 or family_view.json['items']:
            raise RuntimeError('Revoked family comment remained visible')

        task_payload = {'title': 'QA personal task', 'planned_on': '2026-12-19',
                        'deadline_local': '2026-12-19T15:00:00Z',
                        'idempotency_key': 'qa-personal-task-qualification-01'}
        personal = command('student', 'task.create', task_payload)
        if not command('student', 'task.create', task_payload).get('replay'):
            raise RuntimeError('Personal task creation was not idempotent')
        task_id = personal['id']
        task_view = client.post('/tg-app/api/workspace', headers=sessions['student'],
                                json={'context': 'student', 'section': 'tasks'})
        if (task_view.status_code != 200 or not any(
                item['id'] == task_id and item.get('deadline') == '2026-12-19T15:00:00Z'
                for item in task_view.json['items'])):
            raise RuntimeError('Personal task was not visible with its deadline')
        update = {'id': task_id, 'revision': personal['revision'], 'status': 'completed', 'confirmed': True}
        for role, data, status in (
                ('teacher', update, 404),
                ('student', {**update, 'confirmed': False}, 400)):
            response = client.post('/tg-app/api/workspace/command', headers=sessions[role],
                                   json={'context': role, 'action': 'task.update', 'data': data})
            if response.status_code != status:
                raise RuntimeError('Personal task permission or confirmation failed')
        command('student', 'task.update', update)
        stale = client.post('/tg-app/api/workspace/command', headers=sessions['student'],
                            json={'context': 'student', 'action': 'task.update', 'data': update})
        if stale.status_code != 409:
            raise RuntimeError('Stale personal task update was not rejected')

        before = detail('student').json
        if not before or not before.get('can_start') or before['tasks']:
            raise RuntimeError('Unexpected student work state')
        command('student', 'work.start', {'id': sid, 'version': before['version']})
        active = detail('student').json
        saved = command('student', 'work.save', {'id': sid, 'version': active['version'],
                                                'answers': {str(tid): 'QA answer'}})
        upload = client.post(f'/tg-app/api/workspace/work/{sid}/upload', headers=sessions['student'],
                             data={'context': 'student', 'task_id': str(tid),
                                   'file': (io.BytesIO(b'QA attachment'), 'qa.txt')})
        if upload.status_code != 200 or saved['version'] == upload.json['version']:
            raise RuntimeError('Work attachment was not saved')
        command('student', 'work.submit', {'id': sid, 'version': upload.json['version'], 'confirmed': True})
        review = detail('teacher').json
        if not review.get('can_review') or review['tasks'][0]['value'] != 'QA answer':
            raise RuntimeError('Teacher could not review the submitted work')
        payload = {'id': sid, 'version': review['version'], 'mode': 'publish', 'confirmed': True,
                   'idempotency_key': 'qa-review-qualification-01', 'feedback': 'QA feedback',
                   'scores': [{'assignment_task_id': tid, 'score': 4, 'comment': 'QA score'}]}
        command('teacher', 'work.review', payload)
        if not command('teacher', 'work.review', payload).get('replay') or detail('student').json['percentage'] != 80:
            raise RuntimeError('Published review or idempotency failed')
        if detail('parent').json['tasks']:
            raise RuntimeError('Parent received private task content')
        cancel = {'id': lid, 'expected_start': start, 'confirmed': True, 'idempotency_key': 'qa-cancel-qualification-01'}
        command('teacher', 'lesson.cancel', cancel)
        if not command('teacher', 'lesson.cancel', cancel).get('replay'):
            raise RuntimeError('Lesson cancellation was not idempotent')

        support = {'id': report_id, 'status': 'in_progress', 'expected_status': 'new', 'reason': 'QA check',
                   'confirmed': True, 'idempotency_key': 'qa-support-qualification-01'}
        denied = client.post('/tg-app/api/workspace/command', headers=sessions['teacher'],
                             json={'context': 'teacher', 'action': 'support.status', 'data': support})
        if denied.status_code != 403:
            raise RuntimeError('Teacher could manage an administrative request')
        command('admin', 'support.status', support)
        if not command('admin', 'support.status', support).get('replay'):
            raise RuntimeError('Administrative action was not idempotent')
        command('admin', 'moderation.review', {'id': bank_id, 'status': 'ok', 'expected_status': 'new',
                'notes': 'QA reviewed', 'confirmed': True, 'idempotency_key': 'qa-moderation-qualification-01'})
        metrics = client.post('/tg-app/api/workspace', headers=sessions['creator'],
                              json={'context': 'creator', 'section': 'metrics'})
        if metrics.status_code != 200 or not metrics.json.get('metrics'):
            raise RuntimeError('Creator metrics unavailable')
        with app.app_context():
            if (db.session.get(PlatformBugReport, report_id).status != 'in_progress'
                    or not TaskReview.query.filter_by(task_id=bank_id, status='ok').one_or_none()
                    or AuditLog.query.filter_by(action='support_ticket_updated', user_id=104).count() != 1):
                raise RuntimeError('Administrative changes or audit were not persisted')
            bot_navigation()
            db.session.expire_all()
            if db.session.get(Lesson, bot_lesson_id).status != 'cancelled':
                raise RuntimeError('Bot confirmation did not cancel the platform lesson')
            deadline_work = Assignment(title='QA deadline reminder', assignment_type='homework', created_by_id=101,
                                       deadline=datetime.now(timezone.utc) + timedelta(minutes=59))
            db.session.add(deadline_work)
            db.session.flush()
            db.session.add(Submission(assignment_id=deadline_work.assignment_id, student_id=201, status='ASSIGNED'))
            from app.timespace.models import PersonalTask
            due = datetime.now(timezone.utc)
            db.session.add(PersonalTask(owner_user_id=102, title='QA personal reminder', timezone_name='Europe/Moscow',
                created_at=due - timedelta(minutes=2), deadline_at=due - timedelta(seconds=30)))
            db.session.commit()
            set_user_notification_preference(102, 'student', 'assignment_deadline_1h', True)
            set_user_notification_preference(102, 'student', 'personal_task_due', True)
            from app.models import Tasks, TaskTemplate, TemplateTask
            from app.assignments import telegram_builder
            from app.telegram.workspace import WorkspaceError
            teacher = db.session.get(User, 101)
            owned = Tasks(task_number=2, content_html='QA private bank', created_by_id=101, is_active=True)
            shared = Tasks(task_number=3, content_html='Outside Sandbox', is_active=True)
            template = TaskTemplate(name='QA template', template_type='homework', created_by=101, is_active=True)
            db.session.add_all([owned, shared, template])
            db.session.flush()
            db.session.add(TemplateTask(template_id=template.template_id, task_id=shared.task_id))
            db.session.commit()
            environment = os.environ['ENVIRONMENT']
            try:
                os.environ['ENVIRONMENT'] = 'sandbox'
                bank = telegram_builder.selection(teacher, 'teacher', {'mode': 'bank'})['items']
                if {row['id'] for row in bank} != {owned.task_id} or telegram_builder._allowed(teacher, shared):
                    raise RuntimeError('Sandbox task bank exposed an external record')
                try:
                    telegram_builder.selection(teacher, 'teacher', {'mode': 'template', 'template_id': template.template_id})
                except WorkspaceError as error:
                    if error.status != 409:
                        raise
                else:
                    raise RuntimeError('Sandbox template exposed an external task')
            finally:
                os.environ['ENVIRONMENT'] = environment
            from app.models import UserRole
            import redis
            db.session.add(UserRole(user_id=101, role='admin'))
            db.session.commit()
        switched = client.post('/tg-app/api/context/switch', headers=sessions['teacher'],
                               json={'active_context': 'admin'})
        if switched.status_code != 200 or switched.json['active_context'] != 'admin':
            raise RuntimeError('Teacher and administrator role switch failed')
        # This Redis belongs exclusively to the disposable qualification environment.
        redis.Redis.from_url(os.environ['REDIS_URL']).flushdb()
        exchange = client.post('/tg-app/api/session', json={'init_data': proof(101, '-restart')})
        if exchange.status_code != 200:
            raise RuntimeError('Session after Redis restart failed')
        headers = {'Authorization': 'Bearer ' + exchange.json['token']}
        home = client.post('/tg-app/api/workspace', headers=headers, json={'section': 'home'})
        if home.status_code != 200 or home.json['context'] != 'admin':
            raise RuntimeError('Selected role did not survive Redis loss')
        with app.app_context():
            UserRole.query.filter_by(user_id=101, role='admin').delete()
            db.session.commit()
        home = client.post('/tg-app/api/workspace', headers=headers, json={'section': 'home'})
        denied = client.post('/tg-app/api/workspace', headers=headers, json={'section': 'users', 'context': 'admin'})
        if home.status_code != 200 or home.json['context'] != 'teacher' or denied.status_code != 403:
            raise RuntimeError('Revoked role remained active or prevented recovery')
    return {'ready': True, 'roles': 5, 'parent_isolation': True, 'learning_evidence': True, 'proof_replay': True,
            'work_lifecycle': True, 'personal_tasks': True, 'bank_isolation': True, 'role_persistence': True, 'attachment': True, 'lesson_cancel': True, 'bot_navigation': True,
            'administration': True, 'creator_metrics': True, 'deadline_reminders': True, 'family_comments': True}


def background(mode):
    import importlib
    import runpy
    from celery_app import celery
    contract = os.environ.get('ORISTERA_TELEGRAM_QUAL_WORKER_CONTRACT')
    if contract:
        baseline = SimpleNamespace(**runpy.run_path(contract))
    else:
        from scripts.ops import sandbox_baseline_worker as baseline
    tasks = baseline.qualified_tasks(os.environ) if mode != 'worker-rollback' else baseline.TASKS
    for name in sorted(tasks):
        importlib.import_module(name.rsplit('.', 1)[0])
    celery.loader.import_default_modules()
    celery.conf.update(broker_url=os.environ['CELERY_BROKER_URL'],
                       result_backend=os.environ['CELERY_RESULT_BACKEND'], task_always_eager=False,
                       task_ignore_result=True)
    if mode == 'beat':
        schedule = baseline.workspace_beat_schedule(celery.conf.beat_schedule)
        # Accelerate only the disposable test scheduler.
        celery.conf.beat_schedule = {key: {**value, 'schedule': 1.0} for key, value in schedule.items()}
        tmp = os.environ['ORISTERA_TELEGRAM_QUAL_TMP']
        celery.start(['beat', '--loglevel=ERROR', '--schedule=' + tmp + '/beat-schedule',
                      '--pidfile=' + tmp + '/beat.pid'])
        return
    if not tasks <= set(celery.tasks):
        raise RuntimeError('Worker task registration is incomplete')
    for name in tuple(celery.tasks):
        if name.startswith('app.') and name not in tasks:
            celery.tasks.pop(name)
    celery.conf.update(include=(), imports=())
    celery.worker_main(['worker', '--pool=solo', '--concurrency=1', '--without-gossip', '--without-mingle',
                        '--without-heartbeat', '--loglevel=ERROR', '--hostname=telegram-qualification@local'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('candidate', 'rollback-ready', 'rollback', 'worker-candidate',
                                         'worker-rollback', 'beat'))
    args = parser.parse_args()
    try:
        isolate()
        result = background(args.mode) if args.mode.startswith('worker-') or args.mode == 'beat' else web(args.mode)
        if result is not None:
            print('TELEGRAM_QA_RESULT ' + json.dumps(result, sort_keys=True), flush=True)
    except Exception as error:
        frames = traceback.extract_tb(error.__traceback__)
        message = str(error) if isinstance(error, RuntimeError) else 'Probe execution failed'
        print('TELEGRAM_QA_ERROR ' + json.dumps({'type': type(error).__name__, 'message': message,
              'frames': [f'{Path(frame.filename).name}:{frame.lineno}' for frame in frames[-5:]]}), flush=True)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
