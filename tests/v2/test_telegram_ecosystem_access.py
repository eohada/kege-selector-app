"""Exercise Telegram object access with deliberately different user and student IDs."""
import hashlib
import hmac
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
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
