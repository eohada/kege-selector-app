"""Release regression coverage for the live V2 individual lesson room."""

import io
import json
import re
from datetime import datetime, timezone
from time import sleep

from tests.v2.test_role_lifecycle_recovery import login_as


def _create_lesson_context(app, role_users, *, private_note='Только для преподавателя'):
    from app import db
    from app.models import Lesson, LessonTask, Tasks

    with app.app_context():
        task = Tasks(
            task_number=7,
            content_html='<p>Проверьте рабочее поле.</p>',
            answer='42',
            starter_code='print(42)',
            is_active=True,
        )
        lesson = Lesson(
            student_id=role_users['student_id'],
            lesson_date=datetime.now(timezone.utc),
            duration=60,
            status='in_progress',
            topic='Release lesson room',
            review_summaries={
                '_studio': {
                    'phase': 'practice',
                    'active_pane': 'work',
                    'follow_student': True,
                    'timer': {'mode': 'phase', 'seconds': 900, 'running': True, 'updated_at': None},
                    'phase_timers': {'preparation': 600, 'practice': 900, 'reflection': 600},
                    'phase_durations': {'preparation': 600, 'practice': 2400, 'reflection': 600},
                    'agenda': [],
                    'teacher_private_note': private_note,
                    'guidance': {'next_step': 'Составь короткий план.', 'hints': ['Начни со входных данных.']},
                    'board': {'strokes': [], 'revision': 0},
                },
            },
        )
        db.session.add_all([task, lesson])
        db.session.flush()
        lesson_task = LessonTask(
            lesson_id=lesson.lesson_id,
            task_id=task.task_id,
            assignment_type='classwork',
            status='pending',
        )
        db.session.add(lesson_task)
        db.session.commit()
        return lesson.lesson_id, lesson_task.lesson_task_id


def test_canvas_pro_workspace_assets_are_qa_pilot_only(app, client, role_users):
    lesson_id, _ = _create_lesson_context(app, role_users)
    login_as(client, role_users['tutor_id'], 'tutor')

    def room_config():
        response = client.get(f'/lesson/{lesson_id}/room')
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        match = re.search(r'<script id="trainer-os-config" type="application/json">(.*?)</script>', html, re.S)
        assert match
        return html, json.loads(match.group(1))

    html, config = room_config()
    assert config['canvas_pro_pilot_enabled'] is False
    assert 'adaptive-workspace.js' not in html
    assert 'canvas-pro-tools.js' not in html

    from app import db
    from app.models import User
    with app.app_context():
        qa_user = User.query.get(role_users['student_user_id'])
        previous_qa_flag = qa_user.is_qa_pool
        qa_user.is_qa_pool = True
        db.session.commit()

    try:
        html, config = room_config()
        assert config['canvas_pro_pilot_enabled'] is True
        assert 'adaptive-workspace.js?v=20261212-r-a0555-pilot1' in html
        assert 'canvas-pro-tools.js?v=20261212-r-a0555-pilot1' in html
    finally:
        with app.app_context():
            qa_user = User.query.get(role_users['student_user_id'])
            qa_user.is_qa_pool = previous_qa_flag
            db.session.commit()


def test_revealing_task_already_exposed_in_another_context_returns_conflict(app, client, role_users):
    from app import db
    from app.models import LessonTask

    lesson_id, first_lesson_task_id = _create_lesson_context(app, role_users)
    with app.app_context():
        first = db.session.get(LessonTask, first_lesson_task_id)
        duplicate = LessonTask(
            lesson_id=lesson_id,
            task_id=first.task_id,
            assignment_type='classwork',
            status='pending',
            is_visible_to_student=False,
        )
        db.session.add(duplicate)
        db.session.commit()
        duplicate_id = duplicate.lesson_task_id

    login_as(client, role_users['tutor_id'], 'tutor')
    response = client.post(
        f'/lesson/{lesson_id}/task/{duplicate_id}/visibility',
        json={'visible': True},
    )

    assert response.status_code == 409
    assert response.get_json()['success'] is False
    assert 'уже выдавалось этому ученику' in response.get_json()['error']
    with app.app_context():
        duplicate = db.session.get(LessonTask, duplicate_id)
        assert duplicate.is_visible_to_student is False


def test_student_room_hides_private_teacher_state_and_preserves_shared_board(app, client, role_users):
    lesson_id, _lesson_task_id = _create_lesson_context(app, role_users)
    login_as(client, role_users['student_user_id'], 'student')

    state = client.get(f'/lesson/{lesson_id}/studio/state')
    assert state.status_code == 200
    payload = state.get_json()
    assert payload['is_teacher'] is False
    assert 'teacher_private_note' not in payload['state']
    assert payload['state']['guidance']['next_step'] == 'Составь короткий план.'

    assert client.post(f'/lesson/{lesson_id}/studio/state', json={'phase': 'reflection'}).status_code == 403
    stroke = client.post(f'/lesson/{lesson_id}/studio/board', json={
        'action': 'append',
        'stroke': {
            'tool': 'line', 'color': '#2563eb', 'width': 4,
            'points': [{'x': 0.1, 'y': 0.1}, {'x': 0.2, 'y': 0.2}],
        },
    })
    assert stroke.status_code == 200
    assert stroke.get_json()['board']['strokes'][-1]['author'] == 'student'
    assert stroke.get_json()['board']['strokes'][-1]['coordinate_space'] == 'relative'
    assert client.post(f'/lesson/{lesson_id}/studio/board', json={'action': 'clear'}).status_code == 403

    signal = client.post(f'/lesson/{lesson_id}/studio/signal', json={'signal': 'need_hint'})
    assert signal.status_code == 200
    assert 'teacher_private_note' not in signal.get_json()['state']


def test_tutor_room_can_manage_materials_and_task_comments(app, client, role_users, tmp_path):
    lesson_id, lesson_task_id = _create_lesson_context(app, role_users)
    app.config['LESSON_UPLOAD_ROOT'] = str(tmp_path / 'lesson-materials')
    login_as(client, role_users['tutor_id'], 'tutor')

    state = client.get(f'/lesson/{lesson_id}/studio/state')
    assert state.status_code == 200
    assert state.get_json()['is_teacher'] is True
    assert state.get_json()['state']['teacher_private_note'] == 'Только для преподавателя'

    rejected = client.post(
        f'/lesson/{lesson_id}/studio/board/image',
        data={'file': (io.BytesIO(b'not-a-real-png-but-an-upload-fixture'), 'board.png')},
        content_type='multipart/form-data',
    )
    assert rejected.status_code == 400

    uploaded = client.post(
        f'/lesson/{lesson_id}/studio/board/image',
        data={'file': (io.BytesIO(
            b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
            b'\x00\x00\x00\x0dIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82'
        ), 'board.png')},
        content_type='multipart/form-data',
    )
    assert uploaded.status_code == 200, uploaded.get_json()
    assert uploaded.get_json()['url'].startswith(f'/files/lessons/{lesson_id}/')

    created = client.post(
        f'/lesson/{lesson_id}/task/{lesson_task_id}/teacher-comment/add',
        json={'body': 'Проверь границы цикла.'},
    )
    assert created.status_code == 200
    comment_id = created.get_json()['comment']['comment_id']
    updated = client.post(f'/lesson/teacher-comment/{comment_id}/update', json={'body': 'Проверь границы и результат.'})
    assert updated.status_code == 200
    assert updated.get_json()['body'] == 'Проверь границы и результат.'
    assert client.post(f'/lesson/teacher-comment/{comment_id}/delete').status_code == 200


def test_unrelated_student_cannot_open_lesson_room(app, client, role_users):
    from app import db
    from app.models import Student, User

    lesson_id, _lesson_task_id = _create_lesson_context(app, role_users)
    with app.app_context():
        outsider = User(username='lesson_room_outsider', email='lesson_room_outsider@example.test', role='student', is_active=True)
        db.session.add(outsider)
        db.session.flush()
        db.session.add(Student(name='Lesson room outsider', user_id=outsider.id, is_active=True))
        db.session.commit()
        outsider_id = outsider.id

    login_as(client, outsider_id, 'student')
    assert client.get(f'/lesson/{lesson_id}/room').status_code == 403


def test_room_chat_uses_persisted_messages_and_author_names(app, client, role_users):
    lesson_id, _lesson_task_id = _create_lesson_context(app, role_users)
    login_as(client, role_users['student_user_id'], 'student')

    sent = client.post(f'/lesson/{lesson_id}/messages/send', json={'body': 'Вопрос по условию'})
    assert sent.status_code == 200, sent.get_json()
    assert sent.get_json()['message_id']

    history = client.get(f'/lesson/{lesson_id}/messages')
    assert history.status_code == 200
    message = history.get_json()['messages'][-1]
    assert message['body'] == 'Вопрос по условию'
    assert message['author_user_id'] == role_users['student_user_id']
    assert message['author_name']

    assert client.post(f'/lesson/{lesson_id}/messages/send', json={'body': ' '}).status_code == 400


def test_board_sync_persists_across_student_reconnect(app, role_users):
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http, student_http = app.test_client(), app.test_client()
    login_as(teacher_http, role_users['tutor_id'], 'tutor')
    login_as(student_http, role_users['student_user_id'], 'student')
    sockets = []

    def connect(http):
        connection = app.socketio.test_client(app, flask_test_client=http, namespace='/lesson')
        sockets.append(connection)
        assert connection.is_connected('/lesson')
        connection.emit('join_lesson', {'lesson_id': lesson_id}, namespace='/lesson')
        connection.emit('whiteboard_join', {'lesson_id': lesson_id}, namespace='/lesson')
        return connection

    def event(connection, name):
        matches = [item for item in connection.get_received('/lesson') if item['name'] == name]
        assert matches, f'Missing {name}'
        return matches[-1]['args'][0]

    try:
        teacher, student = connect(teacher_http), connect(student_http)
        snapshot = event(teacher, 'whiteboard_snapshot')
        event(student, 'whiteboard_snapshot')
        page_id = snapshot['document']['pages'][0]['id']
        operation = {
            'operation_id': 'release-sync-object', 'type': 'object.create', 'page_id': page_id,
            'object': {'id': 'release-shape', 'type': 'shape', 'x': 100, 'y': 100,
                       'width': 120, 'height': 80, 'data': {'shape': 'rect'}},
        }
        teacher.emit('whiteboard_operation', {'lesson_id': lesson_id, 'operation': operation,
                                             'base_version': snapshot['version']}, namespace='/lesson')
        ack = event(teacher, 'whiteboard_ack')
        broadcast = event(student, 'whiteboard_operations')
        assert broadcast['operations'][0]['object']['id'] == 'release-shape'
        assert broadcast['version'] == ack['version']

        student.disconnect(namespace='/lesson')
        student = connect(student_http)
        restored = event(student, 'whiteboard_snapshot')
        assert restored['version'] == ack['version']
        assert any(item['id'] == 'release-shape' for item in restored['document']['pages'][0]['objects'])

        teacher.emit('whiteboard_operation', {'lesson_id': lesson_id, 'operation': operation,
                                             'base_version': ack['version']}, namespace='/lesson')
        assert event(teacher, 'whiteboard_ack')['version'] == ack['version']
    finally:
        for connection in sockets:
            if connection.is_connected('/lesson'):
                connection.disconnect(namespace='/lesson')


def test_whiteboard_named_cursor_and_spotlight_relay(app, role_users):
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http, student_http = app.test_client(), app.test_client()
    login_as(teacher_http, role_users['tutor_id'], 'tutor')
    login_as(student_http, role_users['student_user_id'], 'student')
    sockets = []

    def connect(http):
        connection = app.socketio.test_client(app, flask_test_client=http, namespace='/lesson')
        sockets.append(connection)
        connection.emit('join_lesson', {'lesson_id': lesson_id}, namespace='/lesson')
        connection.emit('whiteboard_join', {'lesson_id': lesson_id}, namespace='/lesson')
        return connection

    try:
        teacher, student = connect(teacher_http), connect(student_http)
        teacher.get_received('/lesson')
        student.get_received('/lesson')

        for enabled in (True, False):
            teacher.emit('whiteboard_pointer', {
                'lesson_id': lesson_id,
                'page_id': 'page_1',
                'pointer': {'x': 142.5, 'y': 86.25, 'private_content': 'drop this'},
                'spotlight': enabled,
                'user_id': -1,
                'name': 'spoofed',
                'color': 'red; position:fixed',
                'private_content': 'drop this too',
            }, namespace='/lesson')
            events = student.get_received('/lesson')
            relayed = [item['args'][0] for item in events if item['name'] == 'whiteboard_pointer']
            assert relayed, 'Authenticated peer did not receive the cursor event'
            payload = relayed[-1]
            assert payload['user_id'] == role_users['tutor_id']
            assert payload['name'] != 'spoofed'
            assert payload['color'] != 'red; position:fixed'
            assert payload['pointer'] == {'x': 142.5, 'y': 86.25}
            assert payload['spotlight'] is enabled
            assert 'private_content' not in payload
            sleep(0.02)  # Keep the second event outside the existing 16 ms server throttle.

        teacher.emit('whiteboard_pointer', {
            'lesson_id': lesson_id,
            'page_id': 'page_1',
            'pointer': {'x': 10_000_001, 'y': 1},
            'spotlight': True,
        }, namespace='/lesson')
        assert not any(item['name'] == 'whiteboard_pointer' for item in student.get_received('/lesson'))
    finally:
        for connection in sockets:
            if connection.is_connected('/lesson'):
                connection.disconnect(namespace='/lesson')


def test_live_stroke_and_room_ui_sync(app, role_users):
    lesson_id, _ = _create_lesson_context(app, role_users)
    teacher_http, student_http = app.test_client(), app.test_client()
    login_as(teacher_http, role_users['tutor_id'], 'tutor')
    login_as(student_http, role_users['student_user_id'], 'student')
    sockets = []

    def connect(http):
        connection = app.socketio.test_client(app, flask_test_client=http, namespace='/lesson')
        sockets.append(connection)
        assert connection.is_connected('/lesson')
        connection.emit('join_lesson', {'lesson_id': lesson_id}, namespace='/lesson')
        connection.emit('whiteboard_join', {'lesson_id': lesson_id}, namespace='/lesson')
        return connection

    def event(connection, name):
        matches = [item for item in connection.get_received('/lesson') if item['name'] == name]
        assert matches, f'Missing {name}'
        return matches[-1]['args'][0]

    try:
        teacher, student = connect(teacher_http), connect(student_http)

        # 1. Live stroke during drag (whiteboard_live_stroke: start & move)
        teacher.emit('whiteboard_live_stroke', {
            'lesson_id': lesson_id,
            'stroke_id': 'strk_live_1',
            'action': 'start',
            'point': {'x': 20, 'y': 25},
            'color': '#ef4444',
            'width': 3,
        }, namespace='/lesson')
        live_start = event(student, 'whiteboard_live_stroke')
        assert live_start['stroke_id'] == 'strk_live_1'
        assert live_start['action'] == 'start'
        page_id = live_start['page_id']
        assert page_id

        # Live move during drag without waiting for mouse release
        teacher.emit('whiteboard_live_stroke', {
            'lesson_id': lesson_id,
            'stroke_id': 'strk_live_1',
            'action': 'move',
            'point': {'x': 30, 'y': 40},
            'page_id': page_id,
        }, namespace='/lesson')
        live_move = event(student, 'whiteboard_live_stroke')
        assert live_move['stroke_id'] == 'strk_live_1'
        assert live_move['action'] == 'move'

        # 2. End of stroke on mouse release (board_stroke)
        completed_stroke = {
            'id': 'strk_live_1',
            'tool': 'pen',
            'color': '#ef4444',
            'width': 3,
            'points': [{'x': 20, 'y': 25}, {'x': 30, 'y': 40}],
            'page_id': page_id,
        }
        teacher.emit('board_stroke', {'lesson_id': lesson_id, 'stroke': completed_stroke}, namespace='/lesson')
        received_stroke = event(student, 'board_stroke')
        assert received_stroke['stroke']['id'] == 'strk_live_1'
        assert received_stroke['stroke']['page_id'] == page_id

        # 3. Room UI sync (window minimize/open)
        teacher.emit('lesson_room_ui', {
            'lesson_id': lesson_id,
            'kind': 'window',
            'window_id': 'code-window',
            'action': 'open',
        }, namespace='/lesson')
        ui_event = event(student, 'lesson_room_ui')
        assert ui_event['kind'] == 'window'
        assert ui_event['window_id'] == 'code-window'
        assert ui_event['action'] == 'open'

        # 4. Reconnecting student gets board snapshot with completed stroke and UI state
        student.disconnect(namespace='/lesson')
        student2 = connect(student_http)
        received_events = student2.get_received('/lesson')
        event_names = [e['name'] for e in received_events]

        assert 'board_snapshot' in event_names
        snap = [e['args'][0] for e in received_events if e['name'] == 'board_snapshot'][-1]
        stroke_ids = [s['id'] for s in snap['strokes']]
        assert 'strk_live_1' in stroke_ids

    finally:
        for connection in sockets:
            if connection.is_connected('/lesson'):
                connection.disconnect(namespace='/lesson')


