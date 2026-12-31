from datetime import datetime, timezone
import pytest

pytestmark = pytest.mark.live_infra

from tests.v2.conftest import login_as


def _theory_fixture(app, role_users):
    from app import db
    from app.models import Course, Lesson, TheoryBlock, TheoryGroup

    with app.app_context():
        course = Course(title='Тестовый курс теории', slug='theory-learning-v2', is_active=True)
        db.session.add(course)
        db.session.flush()
        group = TheoryGroup(course_id=course.id, name='Логика', position=1)
        db.session.add(group)
        db.session.flush()
        first = TheoryBlock(
            course_id=course.id,
            group_id=group.id,
            task_number=1,
            position=1,
            title='Таблицы истинности',
            content=(
                '<!--status:published-->\n'
                'Разберите условие и выберите ответ.\n'
                '[CHECKPOINT key="logic-1" question="Что верно?" '
                'options="A|B|C" answer="B" explanation="B — верный вариант."]'
            ),
        )
        second = TheoryBlock(
            course_id=course.id,
            group_id=group.id,
            task_number=2,
            position=2,
            title='Повторение логики',
            content='<!--status:published-->\nВторой материал.',
        )
        lesson = Lesson(
            student_id=role_users['student_id'],
            exam_course_id=course.id,
            lesson_date=datetime.now(timezone.utc),
            topic='Теория в Studio',
        )
        db.session.add_all([first, second, lesson])
        db.session.commit()
        return {
            'course_id': course.id,
            'first_id': first.id,
            'second_id': second.id,
            'lesson_id': lesson.lesson_id,
        }


def test_student_theory_learning_cycle(app, client, role_users):
    from app import db
    from app.models import StudentTheoryNote, StudentTheoryState, TheoryCheckpointAttempt, TheoryStudyAssignment

    fixture = _theory_fixture(app, role_users)
    with app.app_context():
        db.session.add(TheoryStudyAssignment(
            student_id=role_users['student_id'],
            block_id=fixture['first_id'],
            assigned_by_user_id=role_users['tutor_id'],
            message='Повтори перед уроком.',
        ))
        db.session.commit()

    login_as(client, role_users['student_user_id'], 'student')
    article = client.get(f"/theory/topic/{fixture['first_id']}?course_id={fixture['course_id']}")
    assert article.status_code == 200
    assert 'Что верно?' in article.get_data(as_text=True)
    assert 'data-last-position="0"' in article.get_data(as_text=True)

    assert client.post('/theory/api/progress', json={
        'block_id': fixture['first_id'], 'progress': 37, 'position': 420,
    }).get_json() == {'success': True, 'progress': 37}
    assert client.post('/theory/api/note', json={
        'block_id': fixture['first_id'], 'content': 'Проверить таблицу истинности.',
    }).get_json()['saved'] is True
    assert client.post('/theory/api/bookmark', json={
        'block_id': fixture['first_id'], 'value': True,
    }).get_json()['bookmarked'] is True

    wrong = client.post('/theory/api/checkpoint', json={
        'block_id': fixture['first_id'], 'checkpoint_key': 'logic-1', 'answer': 'A',
    })
    assert wrong.status_code == 200
    assert wrong.get_json()['correct'] is False
    correct = client.post('/theory/api/checkpoint', json={
        'block_id': fixture['first_id'], 'checkpoint_key': 'logic-1', 'answer': 'B',
    })
    assert correct.status_code == 200
    assert correct.get_json()['correct'] is True
    assert correct.get_json()['attempts'] == 2

    completed = client.post('/theory/api/read', json={'block_id': fixture['first_id']})
    assert completed.status_code == 200
    with app.app_context():
        state = StudentTheoryState.query.filter_by(
            student_id=role_users['student_id'], course_id=fixture['course_id'], task_number=1
        ).one()
        assert state.is_read is True
        assert state.reading_progress == 100
        assert state.last_position == 420
        assert StudentTheoryNote.query.filter_by(student_id=role_users['student_id'], block_id=fixture['first_id']).one().content
        attempt = TheoryCheckpointAttempt.query.filter_by(student_id=role_users['student_id'], block_id=fixture['first_id']).one()
        assert attempt.is_correct is True and attempt.attempts_count == 2
        assert TheoryStudyAssignment.query.filter_by(student_id=role_users['student_id'], block_id=fixture['first_id']).one().status == 'completed'


def test_boolean_interactive_offers_two_mutually_exclusive_answers():
    from app.theory.routes import _render_theory_content_html

    rendered = _render_theory_content_html(
        '[INTERACTIVE type="boolean" key="boolean-regression" '
        'prompt="Верно ли утверждение?" answer="true"]'
    )

    assert 'Да, утверждение верно' in rendered
    assert 'Нет, утверждение неверно' in rendered
    assert 'data-interactive-option="true"' in rendered
    assert 'data-interactive-option="false"' in rendered
    assert 'role="radio"' in rendered


def test_theory_experience_keeps_course_identity_and_uses_real_completion(app, client, role_users):
    from app import db
    from app.models import Course, StudentTheoryState, TheoryBlock
    from app.theory.experience import build_experience

    fixture = _theory_fixture(app, role_users)
    with app.app_context():
        other = Course(title='Другой курс', slug='theory-other', is_active=True)
        db.session.add(other)
        db.session.flush()
        db.session.add(TheoryBlock(course_id=other.id, task_number=1, title='Другая тема', content='Материал'))
        db.session.add(StudentTheoryState(
            student_id=role_users['student_id'], course_id=fixture['course_id'],
            task_number=1, is_read=True, reading_progress=100,
        ))
        db.session.commit()
        data = build_experience(role_users['student_id'])
        primary = next(c for c in data['courses'] if c['id'] == fixture['course_id'])
        secondary = next(c for c in data['courses'] if c['id'] == other.id)
        assert primary['progress'] == 50
        assert secondary['progress'] == 0
        assert data['study_minutes'] == 5
        assert data['study_time_display'] == '5 мин'
        assert primary['continue_topic']['id'] == fixture['second_id']
        assert data['continue_topic'] is None  # No opening history, no arbitrary recommendation.
        assert not db.session.dirty
    login_as(client, role_users['student_user_id'], 'student')
    for path in ('/theory', f"/theory/course/{fixture['course_id']}", f"/theory?course_id={fixture['course_id']}"):
        response = client.get(path)
        assert response.status_code == 200
        assert 'data-theory-experience' in response.get_data(as_text=True)


def test_theory_experience_excludes_drafts_and_respects_teacher_locks(app, role_users):
    from app import db
    from app.models import StudentTheoryAccess, TheoryBlock
    from app.theory.experience import build_experience

    fixture = _theory_fixture(app, role_users)
    with app.app_context():
        db.session.add(TheoryBlock(course_id=fixture['course_id'], task_number=3,
                                   title='Секретный черновик', content='<!--status:draft-->\nПриватный текст'))
        db.session.add(StudentTheoryAccess(student_id=role_users['student_id'],
                                          course_id=fixture['course_id'], task_number=1, can_view=False))
        db.session.commit()
        data = build_experience(role_users['student_id'])
        course = next(c for c in data['courses'] if c['id'] == fixture['course_id'])
        assert course['total'] == 2
        assert course['topics'][0]['locked']
        assert course['topics'][0]['description'] is None
        assert course['topics'][0]['pdf_path'] is None
        assert course['topics'][1]['locked']
        assert course['continue_topic'] is None
        assert all('content' not in t for t in course['topics'])


def test_theory_experience_empty_course_renders_without_writes(app, client, role_users):
    from app import db
    from app.models import Course, StudentCourseEnrollment, TheoryGroup

    with app.app_context():
        course = Course(title='Пустой курс', slug='empty-theory', is_active=True)
        db.session.add(course)
        db.session.flush()
        db.session.add(StudentCourseEnrollment(
            student_id=role_users['student_id'], course_id=course.id, is_active=True,
        ))
        db.session.commit()
        course_id = course.id
    login_as(client, role_users['student_user_id'], 'student')
    response = client.get(f'/theory/course/{course_id}')
    assert response.status_code == 200
    assert 'пока нет доступных материалов' in response.get_data(as_text=True)
    with app.app_context():
        assert TheoryGroup.query.filter_by(course_id=course_id).count() == 0


def test_active_empty_course_is_visible_in_student_catalog(app, client, role_users):
    from app import db
    from app.models import Course, StudentCourseEnrollment
    from app.theory.experience import build_experience

    with app.app_context():
        course = Course(title='ЕГЭ Математика — профиль', slug='empty-math-profile', is_active=True)
        db.session.add(course)
        db.session.flush()
        db.session.add(StudentCourseEnrollment(
            student_id=role_users['student_id'], course_id=course.id, is_active=True,
        ))
        db.session.commit()
        course_id = course.id

        experience = build_experience(role_users['student_id'])
        visible_course = next(item for item in experience['courses'] if item['id'] == course_id)
        assert visible_course['enrollment_status'] == 'active'
        assert visible_course['enrolled'] is True
        assert visible_course['total'] == 0

    login_as(client, role_users['student_user_id'], 'student')
    response = client.get('/theory')
    assert response.status_code == 200
    assert 'ЕГЭ Математика — профиль' in response.get_data(as_text=True)


def test_tutor_can_assign_theory_to_scoped_student(app, client, role_users):
    from app import db
    from app.models import TheoryStudyAssignment

    fixture = _theory_fixture(app, role_users)
    login_as(client, role_users['tutor_id'], 'tutor')
    response = client.post(
        f"/theory/manage?course_id={fixture['course_id']}",
        data={
            'action': 'assign_material',
            'block_id': fixture['first_id'],
            'student_id': role_users['student_id'],
            'assignment_message': 'Повтори перед уроком.',
        },
        follow_redirects=False,
    )
    assert response.status_code == 302
    with app.app_context():
        assignment = TheoryStudyAssignment.query.filter_by(
            student_id=role_users['student_id'], block_id=fixture['first_id']
        ).one()
        assert assignment.status == 'assigned'
        assert assignment.message == 'Повтори перед уроком.'


def test_lesson_studio_uses_canonical_theory_and_validates_selected_block(app, client, role_users):
    fixture = _theory_fixture(app, role_users)
    login_as(client, role_users['tutor_id'], 'tutor')

    room = client.get(f"/lesson/{fixture['lesson_id']}/room")
    assert room.status_code == 200
    html = room.get_data(as_text=True)
    assert 'data-view="theory"' in html
    assert f'/theory/topic/{fixture["first_id"]}?course_id={fixture["course_id"]}' in html
    assert '/sandbox/lesson_room/' not in html

    saved = client.post(
        f"/lesson/{fixture['lesson_id']}/studio/state",
        json={
            'active_pane': 'theory',
            'active_theory_block_id': fixture['first_id'],
            'follow_student': True,
        },
    )
    assert saved.status_code == 200
    assert saved.get_json()['state']['active_theory_block_id'] == fixture['first_id']

    invalid = client.post(
        f"/lesson/{fixture['lesson_id']}/studio/state",
        json={'active_theory_block_id': fixture['second_id'] + 9999},
    )
    assert invalid.status_code == 400
