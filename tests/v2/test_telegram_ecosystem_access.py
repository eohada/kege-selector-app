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
import redis

from app.models import Assignment, FamilyTie, Student, Submission, User, UserProfile, db
from app.telegram.family_access import parent_students

TOKEN = 'synthetic-telegram-token'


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


def test_teacher_assignment_builder_uses_scoped_bank_and_is_idempotent(app, family, session_redis):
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
        with app.app_context():
            assignment = db.session.get(Assignment, response.json['id'])
            assert assignment.created_by_id == 104 and len(assignment.tasks) == 1
            assert Submission.query.filter_by(assignment_id=assignment.assignment_id, student_id=202).count() == 1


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
        assert command(103, 'task.update', {'id': task_id, 'revision': 1, 'status': 'completed', 'confirmed': True}).status_code == 404
        assert command(102, 'task.update', {'id': task_id, 'revision': 1, 'status': 'completed'}).status_code == 400
        assert command(102, 'task.update', {'id': task_id, 'revision': 1, 'status': 'completed', 'confirmed': True}).status_code == 200
        assert command(102, 'task.update', {'id': task_id, 'revision': 1, 'status': 'active'}).status_code == 409
        assert view(102, 'tasks').json['items'][0]['badge'] == 'completed'
        assert command(102, 'notification.preference', {'kind': 'not-a-kind', 'enabled': False}).status_code == 400
