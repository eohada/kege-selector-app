from datetime import timedelta
import pytest

pytestmark = pytest.mark.live_infra
from io import BytesIO
import json


def _login_as(client, user_id: int, role: str) -> None:
    try:
        from flask import g
        g.pop('_login_user', None)
    except Exception:
        pass
    with client.session_transaction() as session:
        session['_user_id'] = str(user_id)
        session['_fresh'] = True
        session['sandbox_role'] = role


def test_assignment_lifecycle_uses_only_canonical_v2_endpoints(app, client, role_users):
    """Teacher assignment → student work → manual grading is persisted end to end."""
    from app import db
    from core.db_models import AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks.query.order_by(Tasks.task_id.asc()).first()
        if task is None:
            task = Tasks(task_number=1, content_html='Release fixture task', answer='42')
            db.session.add(task)
            db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    distributed = client.post('/assignments/distribute', json={
        'title': 'Release assignment lifecycle',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 1}],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
    })
    assert distributed.status_code == 201, distributed.get_json()
    assignment_id = distributed.get_json()['assignment_id']

    with app.app_context():
        submission = Submission.query.filter_by(
            assignment_id=assignment_id,
            student_id=role_users['student_id'],
        ).one()
        assignment_task_id = AssignmentTask.query.filter_by(assignment_id=assignment_id).one().assignment_task_id
        submission_id = submission.submission_id

    _login_as(client, role_users['student_user_id'], 'student')
    assert client.get('/submissions').status_code == 200
    assert client.post(f'/submissions/{submission_id}/start').status_code == 200
    assert client.put(f'/submissions/{submission_id}/autosave', json={
        'answers': [{'assignment_task_id': assignment_task_id, 'value': '42'}],
    }).status_code == 200
    submitted = client.post(f'/submissions/{submission_id}/submit', json={
        'task_times': {str(assignment_task_id): 15},
    })
    assert submitted.status_code == 200, submitted.get_json()
    assert submitted.get_json()['status'] in {'SUBMITTED', 'NEEDS_MANUAL_REVIEW', 'GRADED'}

    _login_as(client, role_users['tutor_id'], 'tutor')
    grade_page = client.get(f'/submissions/{submission_id}/grade?legacy=1')
    assert grade_page.status_code == 200
    graded = client.post(f'/submissions/{submission_id}/grade', json={
        'scores': [{'assignment_task_id': assignment_task_id, 'score': 1, 'comment': 'Верно'}],
        'status': 'GRADED',
    })
    assert graded.status_code == 200, graded.get_json()

    with app.app_context():
        final_submission = db.session.get(Submission, submission_id)
        assert final_submission.status == 'GRADED'
        assert final_submission.total_score == 1


def test_submissions_list_avoids_expanding_wide_lesson_rows(app, client, role_users):
    """Wide lesson summaries must stay out of the submission-list eager load."""
    from sqlalchemy import event

    from app import db
    from app.models import Student, User
    from core.db_models import Answer, Assignment, AssignmentTask, Lesson, Submission, Tasks, utc_now

    assignment_titles = []
    submission_statuses = ('ASSIGNED', 'IN_PROGRESS', 'SUBMITTED', 'GRADED')
    with app.app_context():
        engine = db.engine
        for assignment_index in range(4):
            lesson = Lesson(
                student_id=role_users['student_id'],
                topic=f'Wide lesson regression {assignment_index}',
                lesson_date=utc_now(),
                review_summaries={'historical_payload': 'x' * 131072},
            )
            assignment = Assignment(
                title=(
                    f'Python wide lesson assignment {assignment_index}'
                    if assignment_index == 2
                    else f'Wide lesson assignment {assignment_index}'
                ),
                assignment_type='homework',
                deadline=utc_now() + timedelta(days=2),
                created_by_id=role_users['tutor_id'],
                lesson=lesson,
                is_active=True,
            )
            db.session.add(assignment)
            db.session.flush()

            assignment_titles.append(assignment.title)
            assignment_tasks = []
            for task_index in range(4):
                task = Tasks(
                    task_number=990000 + assignment_index * 10 + task_index,
                    content_html='Wide lesson regression task',
                    answer='42',
                    attached_files=(
                        '[{"name":"lesson brief.pdf","url":"/uploads/regression-brief.pdf"}]'
                        if assignment_index == 0 and task_index == 0
                        else None
                    ),
                )
                db.session.add(task)
                db.session.flush()
                assignment_task = AssignmentTask(
                    assignment_id=assignment.assignment_id,
                    task_id=task.task_id,
                    order_index=task_index,
                    max_score=1,
                )
                db.session.add(assignment_task)
                assignment_tasks.append(assignment_task)
            db.session.flush()

            submission = Submission(
                assignment_id=assignment.assignment_id,
                student_id=role_users['student_id'],
                status=submission_statuses[assignment_index],
                assigned_at=(utc_now() - timedelta(days=180)) if assignment_index == 3 else utc_now(),
                submitted_at=(
                    utc_now()
                    if submission_statuses[assignment_index] in {'SUBMITTED', 'GRADED'}
                    else None
                ),
                graded_at=utc_now() if submission_statuses[assignment_index] == 'GRADED' else None,
                max_score=4,
            )
            db.session.add(submission)
            db.session.flush()
            db.session.add_all([
                Answer(
                    submission_id=submission.submission_id,
                    assignment_task_id=assignment_task.assignment_task_id,
                    value='42',
                    is_correct=True,
                )
                for assignment_task in assignment_tasks
            ])

        archived_assignment = Assignment(
            title='Archived assignment should not appear',
            assignment_type='homework',
            deadline=utc_now() + timedelta(days=2),
            created_by_id=role_users['tutor_id'],
            is_active=False,
        )
        revoked_assignment = Assignment(
            title='Revoked assignment should not appear',
            assignment_type='homework',
            deadline=utc_now() + timedelta(days=2),
            created_by_id=role_users['tutor_id'],
            is_active=True,
        )
        db.session.add_all([archived_assignment, revoked_assignment])
        db.session.flush()
        db.session.add_all([
            Submission(
                assignment_id=archived_assignment.assignment_id,
                student_id=role_users['student_id'],
                status='ASSIGNED',
            ),
            Submission(
                assignment_id=revoked_assignment.assignment_id,
                student_id=role_users['student_id'],
                status='REVOKED',
            ),
        ])
        db.session.commit()

    statements = []

    def capture_select(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.lstrip().lower().startswith('select'):
            statements.append(statement.lower())

    event.listen(engine, 'before_cursor_execute', capture_select)
    try:
        _login_as(client, role_users['student_user_id'], 'student')
        response = client.get('/submissions')
    finally:
        event.remove(engine, 'before_cursor_execute', capture_select)

    assert response.status_code == 200
    body = response.get_data(as_text=True)
    assert all(title in body for title in assignment_titles)
    assert '"icon_type": "python"' in body
    assert 'lesson brief.pdf' in body
    assert 'Archived assignment should not appear' not in body
    assert 'Revoked assignment should not appear' not in body
    assert statements
    route_statements = [
        statement for statement in statements
        if 'from "submissions"' in statement
        or ('from "lessons"' in statement and 'where "lessons".student_id' in statement)
    ]
    wide_lesson_selects = [statement for statement in route_statements if 'review_summaries' in statement]
    assert not wide_lesson_selects, '\n'.join(wide_lesson_selects)
    assert not any(
        'answers' in statement and 'assignmenttasks' in statement
        for statement in route_statements
    )

    with app.app_context():
        no_work_user = User(
            username='v2_empty_student',
            email='v2_empty_student@example.test',
            role='student',
            is_active=True,
        )
        db.session.add(no_work_user)
        db.session.flush()
        no_work_student = Student(name='V2 Empty Student', user_id=no_work_user.id, is_active=True)
        db.session.add(no_work_student)
        db.session.commit()
        no_work_user_id = no_work_user.id

    _login_as(client, no_work_user_id, 'student')
    assert client.get('/submissions').status_code == 200


def test_assignment_and_lesson_publication_records_one_task_exposure(app, role_users):
    """The same publication through an assignment and lesson is one exposure."""
    from app import db
    from core.db_models import (
        Assignment, AssignmentTask, Lesson, LessonTask, StudentTaskSeen, Submission, Tasks, utc_now,
    )

    with app.app_context():
        student_id = role_users['student_id']
        task = Tasks(
            task_number=9491,
            content_html='<p>Exposure listener regression</p>',
            answer='42',
            answer_spec={'type': 'short_answer', 'grading_mode': 'exact'},
        )
        lesson = Lesson(student_id=student_id, topic='Exposure listener regression', status='planned')
        assignment = Assignment(
            title='Exposure listener regression',
            assignment_type='homework',
            deadline=utc_now() + timedelta(days=2),
            created_by_id=role_users['tutor_id'],
            lesson=lesson,
            is_active=True,
        )
        db.session.add_all([task, lesson, assignment])
        db.session.flush()
        link = LessonTask(
            lesson_id=lesson.lesson_id,
            task_id=task.task_id,
            assignment_type='homework',
            is_visible_to_student=False,
        )
        db.session.add_all([
            link,
            AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, max_score=1),
            Submission(
                assignment_id=assignment.assignment_id,
                student_id=student_id,
                status='ASSIGNED',
                max_score=1,
            ),
        ])
        link.is_visible_to_student = True
        db.session.commit()

        exposures = StudentTaskSeen.query.filter_by(student_id=student_id, task_id=task.task_id).all()
        assert len(exposures) == 1
        assert exposures[0].source == 'lesson'
        assert exposures[0].normal_use_count == 1


def test_unrelated_lesson_and_assignment_cannot_publish_the_same_task(app, role_users):
    import pytest
    from app import db
    from app.task_bank.exposure import TaskExposureConflict
    from core.db_models import Assignment, AssignmentTask, Lesson, LessonTask, Submission, Tasks, utc_now

    with app.app_context():
        student_id = role_users['student_id']
        task = Tasks(task_number=9492, content_html='Unrelated exposure', answer='42')
        lesson = Lesson(student_id=student_id, topic='Unrelated lesson', status='planned')
        assignment = Assignment(title='Unrelated assignment', assignment_type='homework',
                                deadline=utc_now() + timedelta(days=2), created_by_id=role_users['tutor_id'])
        db.session.add_all([task, lesson, assignment])
        db.session.flush()
        db.session.add_all([
            LessonTask(lesson_id=lesson.lesson_id, task_id=task.task_id, assignment_type='homework',
                       is_visible_to_student=True),
            AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, max_score=1),
            Submission(assignment_id=assignment.assignment_id, student_id=student_id, status='ASSIGNED'),
        ])
        with pytest.raises(TaskExposureConflict):
            db.session.commit()
        db.session.rollback()


def test_resubmission_clears_active_revision_flag_and_keeps_grade_history(app, client, role_users):
    from app import db
    from app.assignments.evaluation_history import current_answer_evaluation, record_answer_evaluation
    from core.db_models import (
        Answer, AnswerEvaluationRevision, Assignment, AssignmentTask, Submission, Tasks, utc_now,
    )

    cases = []
    with app.app_context():
        for suffix, attempts_per_task in ((1, False), (2, True)):
            task = Tasks(
                task_number=9400 + suffix,
                content_html=f'<p>Исправление ответа {suffix}</p>',
                answer='42',
                answer_spec={'type': 'short_answer', 'grading_mode': 'exact'},
            )
            assignment = Assignment(
                title=f'Revision resubmission {suffix}',
                assignment_type='homework',
                deadline=utc_now() + timedelta(days=2),
                created_by_id=role_users['tutor_id'],
                allow_separate_submission=True,
                attempts_per_task=attempts_per_task,
                max_attempts_default=3,
                is_active=True,
            )
            db.session.add_all([task, assignment])
            db.session.flush()
            assignment_task = AssignmentTask(
                assignment_id=assignment.assignment_id,
                task_id=task.task_id,
                order_index=0,
                max_score=1,
            )
            submission = Submission(
                assignment_id=assignment.assignment_id,
                student_id=role_users['student_id'],
                status='RETURNED',
                max_score=1,
            )
            db.session.add_all([assignment_task, submission])
            db.session.flush()
            answer = Answer(
                submission_id=submission.submission_id,
                assignment_task_id=assignment_task.assignment_task_id,
                value='41',
                score=0,
                max_score=1,
                is_correct=False,
                needs_revision=True,
                attempts_used=1,
            )
            db.session.add(answer)
            db.session.flush()
            record_answer_evaluation(
                answer,
                method='teacher_manual',
                actor_user_id=role_users['tutor_id'],
                score=0,
                max_score=1,
                is_correct=False,
            )
            cases.append((submission.submission_id, assignment_task.assignment_task_id, attempts_per_task))
        db.session.commit()

    for submission_id, assignment_task_id, attempts_per_task in cases:
        _login_as(client, role_users['student_user_id'], 'student')
        if attempts_per_task:
            response = client.post(f'/submissions/{submission_id}/submit-task', json={
                'assignment_task_id': assignment_task_id,
                'value': '42',
            })
            assert response.status_code == 200, response.get_json()
        else:
            saved = client.put(f'/submissions/{submission_id}/autosave', json={
                'answers': [{'assignment_task_id': assignment_task_id, 'value': '42'}],
            })
            assert saved.status_code == 200, saved.get_json()

        submitted = client.post(f'/submissions/{submission_id}/submit', json={})
        assert submitted.status_code == 200, submitted.get_json()

        with app.app_context():
            answer = Answer.query.filter_by(
                submission_id=submission_id,
                assignment_task_id=assignment_task_id,
            ).one()
            submission = db.session.get(Submission, submission_id)
            revisions = AnswerEvaluationRevision.query.filter_by(answer_id=answer.answer_id).order_by(
                AnswerEvaluationRevision.revision_no.asc(),
            ).all()
            current = current_answer_evaluation(answer.answer_id)
            assert submission.status == 'GRADED'
            assert answer.needs_revision is False
            assert answer.is_correct is True and answer.score == 1
            assert len(revisions) == 2
            assert revisions[0].state == 'superseded'
            assert current.revision_id == revisions[1].revision_id
            assert current.state == 'current' and current.is_correct is True


def test_submission_datetime_notification_is_persisted_with_outbox(app, client, role_users):
    from app import db
    from core.db_models import Assignment, AssignmentTask, Submission, Tasks, TelegramDelivery, User, UserNotification, UserProfile, utc_now

    creator_id = role_users['creator_id']
    with app.app_context():
        db.session.get(User, creator_id).is_demo_user = False
        db.session.add(UserProfile(user_id=creator_id, telegram_chat_id=990001, telegram_notifications_enabled=True))
        task = Tasks(task_number=199, content_html='Notification serialization fixture', answer='42')
        db.session.add(task)
        db.session.commit()
        task_id = task.task_id

    _login_as(client, creator_id, 'creator')
    distributed = client.post('/assignments/distribute', json={
        'title': 'Notification datetime regression',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 1}],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
    })
    assert distributed.status_code == 201, distributed.get_json()

    with app.app_context():
        assignment = db.session.get(Assignment, distributed.get_json()['assignment_id'])
        assert assignment.created_by_id == creator_id
        submission = Submission.query.filter_by(
            assignment_id=assignment.assignment_id,
            student_id=role_users['student_id'],
        ).one()
        submission_id = submission.submission_id
        assignment_task_id = AssignmentTask.query.filter_by(
            assignment_id=submission.assignment_id,
        ).one().assignment_task_id

    _login_as(client, role_users['student_user_id'], 'student')
    assert client.post(f'/submissions/{submission_id}/start').status_code == 200
    assert client.put(f'/submissions/{submission_id}/autosave', json={
        'answers': [{'assignment_task_id': assignment_task_id, 'value': '42'}],
    }).status_code == 200
    submitted = client.post(f'/submissions/{submission_id}/submit', json={})
    assert submitted.status_code == 200, submitted.get_json()
    duplicate_submit = client.post(f'/submissions/{submission_id}/submit', json={})
    assert duplicate_submit.status_code in {400, 403, 409}

    with app.app_context():
        notification = UserNotification.query.filter_by(
            user_id=creator_id,
            kind='teacher_homework_submitted',
        ).one()
        submitted_at = notification.meta['submitted_at']
        assert isinstance(submitted_at, str) and submitted_at
        delivery = TelegramDelivery.query.filter_by(
            notification_id=notification.notification_id,
        ).one()
        assert delivery.payload['meta']['submitted_at'] == submitted_at


def test_creator_can_save_grade_while_using_student_preview(app, client, role_users):
    """Student preview persona must not override a creator's grading permission."""
    from app import db
    from core.db_models import Answer, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks(task_number=903, content_html='Preview grading task', answer='42')
        db.session.add(task)
        db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    distributed = client.post('/assignments/distribute', json={
        'title': 'Creator preview grading',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 1}],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
    })
    assert distributed.status_code == 201, distributed.get_json()

    with app.app_context():
        submission = Submission.query.filter_by(
            assignment_id=distributed.get_json()['assignment_id'],
            student_id=role_users['student_id'],
        ).one()
        assignment_task_id = AssignmentTask.query.filter_by(assignment_id=submission.assignment_id).one().assignment_task_id
        submission_id = submission.submission_id

    _login_as(client, role_users['student_user_id'], 'student')
    assert client.post(f'/submissions/{submission_id}/start').status_code == 200
    assert client.put(f'/submissions/{submission_id}/autosave', json={
        'answers': [{'assignment_task_id': assignment_task_id, 'value': '42'}],
    }).status_code == 200
    assert client.post(f'/submissions/{submission_id}/submit', json={
        'task_times': {str(assignment_task_id): 15},
    }).status_code == 200

    _login_as(client, role_users['creator_id'], 'student')
    saved = client.post(f'/submissions/{submission_id}/grade', json={
        'scores': [{'assignment_task_id': assignment_task_id, 'score': 1, 'comment': 'Проверено вручную'}],
        'teacher_feedback': 'Оценка сохранена из режима предпросмотра ученика.',
        'status': 'GRADED',
    })
    assert saved.status_code == 200, saved.get_json()
    assert saved.get_json()['success'] is True

    autosaved = client.post(f'/submissions/{submission_id}/grade', json={
        'scores_only': True,
        'scores': [{'assignment_task_id': assignment_task_id, 'score': 1}],
    })
    assert autosaved.status_code == 200, autosaved.get_json()
    with app.app_context():
        answer = db.session.query(Answer).filter_by(
            submission_id=submission_id,
            assignment_task_id=assignment_task_id,
        ).one()
        final_submission = db.session.get(Submission, submission_id)
        assert answer.score == 1
        assert answer.teacher_comment == 'Проверено вручную'
        assert final_submission.total_score == 1
        assert final_submission.teacher_feedback == 'Оценка сохранена из режима предпросмотра ученика.'

    from app.task_workspace.service import resolve_workspace_context
    from core.db_models import User
    with app.test_request_context():
        creator = db.session.get(User, role_users['creator_id'])
        workspace = resolve_workspace_context(creator, 'submission_task', submission_id, assignment_task_id)
        nav_item = next(item for item in workspace.tasks_nav if item['assignment_task_id'] == assignment_task_id)
        assert nav_item['teacher_comment'] == 'Проверено вручную'


def test_teacher_review_shows_the_exact_student_answer_value(app, client, role_users):
    """The review page must expose the value the student actually saved, including structured JSON."""
    from app import db
    from core.db_models import AssignmentTask, Submission, Tasks, utc_now

    saved_value = '{"A":"north","B":"south"}'
    with app.app_context():
        task = Tasks(
            task_number=902,
            content_html='Сопоставьте направления',
            answer_spec={
                'type': 'matching',
                'pairs': [{'key': 'A', 'left': 'Первая точка'}, {'key': 'B', 'left': 'Вторая точка'}],
                'options': [{'value': 'north', 'label': 'Север'}, {'value': 'south', 'label': 'Юг'}],
            },
        )
        db.session.add(task)
        db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    distributed = client.post('/assignments/distribute', json={
        'title': 'Visible student response',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 1}],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
    })
    assert distributed.status_code == 201, distributed.get_json()

    with app.app_context():
        submission = Submission.query.filter_by(assignment_id=distributed.get_json()['assignment_id']).one()
        assignment_task_id = AssignmentTask.query.filter_by(assignment_id=submission.assignment_id).one().assignment_task_id
        submission_id = submission.submission_id

    _login_as(client, role_users['student_user_id'], 'student')
    assert client.post(f'/submissions/{submission_id}/start').status_code == 200
    assert client.put(f'/submissions/{submission_id}/autosave', json={
        'answers': [{'assignment_task_id': assignment_task_id, 'value': saved_value}],
    }).status_code == 200

    _login_as(client, role_users['tutor_id'], 'tutor')
    review = client.get(f'/submissions/{submission_id}/grade')
    assert review.status_code == 302
    assert '/task-workspace/?context_type=submission_task' in review.headers['Location']
    review_workspace = client.get(review.headers['Location'])
    assert review_workspace.status_code == 200
    assert b'data-boostudy-mode="review"' in review_workspace.data
    assert b'id="review-student-answer-box"' in review_workspace.data
    assert b'north' in review_workspace.data and b'south' in review_workspace.data


def test_teacher_review_state_keeps_zero_score_distinct_from_unreviewed(app, client, role_users):
    """A deliberate zero is persisted together with review state, without fabricating other answers."""
    from app import db
    from core.db_models import Answer, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks(task_number=401, content_html='Проверка нулевого балла', answer='42')
        db.session.add(task)
        db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    distributed = client.post('/assignments/distribute', json={
        'title': 'Review state without false zero',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 1}],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
    })
    assert distributed.status_code == 201, distributed.get_json()

    with app.app_context():
        submission = Submission.query.filter_by(assignment_id=distributed.get_json()['assignment_id']).one()
        assignment_task_id = AssignmentTask.query.filter_by(assignment_id=submission.assignment_id).one().assignment_task_id
        submission_id = submission.submission_id

    saved = client.post(f'/submissions/{submission_id}/grade', json={
        'scores_only': True,
        'scores': [{'assignment_task_id': assignment_task_id, 'score': 0, 'comment': 'Нужно доработать'}],
        'reviewed_assignment_task_ids': [assignment_task_id],
    })
    assert saved.status_code == 200, saved.get_json()

    with app.app_context():
        answer = Answer.query.filter_by(submission_id=submission_id, assignment_task_id=assignment_task_id).one()
        submission = db.session.get(Submission, submission_id)
        assert answer.score == 0
        assert answer.reviewed_at is not None
        assert submission.total_score == 0
        assert submission.max_score == 1


def test_teacher_quick_comments_are_private_and_persisted(app, client, role_users):
    """Teacher snippets are saved per teacher and are unavailable to the student role."""
    _login_as(client, role_users['tutor_id'], 'tutor')
    created = client.post('/teacher/quick-comments', json={'text': 'Проверь граничные случаи'})
    assert created.status_code == 201, created.get_json()
    item = created.get_json()['item']

    listed = client.get('/teacher/quick-comments')
    assert listed.status_code == 200
    assert item in listed.get_json()['items']

    _login_as(client, role_users['student_user_id'], 'student')
    forbidden = client.get('/teacher/quick-comments')
    assert forbidden.status_code == 403

    _login_as(client, role_users['tutor_id'], 'tutor')
    deleted = client.delete('/teacher/quick-comments', json={'id': item['id']})
    assert deleted.status_code == 200, deleted.get_json()


def test_v2_assignment_builder_uses_live_contracts_and_publishes_draft(app, client, role_users):
    """The public constructor renders the V2 canvas and never calls sandbox-only APIs."""
    from app import db
    from core.db_models import Assignment, Tasks, utc_now

    with app.app_context():
        task = Tasks.query.order_by(Tasks.task_id.asc()).first()
        if task is None:
            task = Tasks(task_number=1, content_html='V2 builder fixture task', answer='42')
            db.session.add(task)
            db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    page = client.get('/assignments/create')
    assert page.status_code == 200
    assert 'Работа • выбрать и отправить'.encode('utf-8') in page.data
    assert 'Автоматически, где возможно'.encode('utf-8') in page.data
    assert 'Проверю всю работу вручную'.encode('utf-8') in page.data
    assert 'Выбрать из банка'.encode('utf-8') in page.data
    assert 'Создать своё'.encode('utf-8') in page.data
    assert 'Откуда берём задания?'.encode('utf-8') not in page.data
    assert b'/sandbox/api/create_assignment' not in page.data

    tasks_response = client.get(f'/assignments/api/create/tasks?ids={task_id}')
    assert tasks_response.status_code == 200
    assert tasks_response.get_json()['tasks'][0]['task_id'] == task_id

    draft_response = client.post('/assignments/api/create/draft', json={
        'title': 'V2 draft',
        'assignment_type': 'homework',
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
        'tasks': [{'task_id': task_id, 'max_score': 2}],
    })
    assert draft_response.status_code == 200, draft_response.get_json()
    draft_id = draft_response.get_json()['assignment_id']

    draft_page = client.get(f'/assignments/create?assignment_id={draft_id}')
    assert draft_page.status_code == 200
    assert f'Черновик ID #{draft_id}'.encode('utf-8') in draft_page.data

    published = client.post('/assignments/distribute', json={
        'draft_id': draft_id,
        'title': 'V2 published work',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 2}],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
    })
    assert published.status_code == 201, published.get_json()
    with app.app_context():
        assert db.session.get(Assignment, draft_id) is None
        assert db.session.get(Assignment, published.get_json()['assignment_id']).is_active is True


def test_assignment_templates_open_in_a_dedicated_catalog(app, client, role_users):
    """Template selection is a separate V2 page and keeps the create flow canonical."""
    from app import db
    from core.db_models import TaskTemplate
    with app.app_context():
        if not TaskTemplate.query.filter_by(is_active=True).first():
            db.session.add(TaskTemplate(name='Test Template', description='Desc', template_type='homework', is_active=True))
            db.session.commit()

    _login_as(client, role_users['tutor_id'], 'tutor')
    catalog = client.get('/assignments/templates')
    assert catalog.status_code == 200
    assert 'Выберите готовый шаблон'.encode('utf-8') in catalog.data
    assert b'id="template-search"' in catalog.data
    assert b'/assignments/create?source=template' in catalog.data


    create_page = client.get('/assignments/create')
    assert create_page.status_code == 200
    assert b'id="templates-modal"' not in create_page.data
    assert b'/assignments/templates' in create_page.data


def test_assignment_template_preview_exposes_real_task_conditions(app, client, role_users):
    """A teacher can inspect a template's actual tasks before adding it to an assignment."""
    from app import db
    from core.db_models import TaskTemplate, Tasks, TemplateTask

    with app.app_context():
        task = Tasks(
            task_number=903,
            source_prototype='author/python-ege-curriculum/PY-L07-05',
            content_html='<p>Уникальное условие предпросмотра</p><pre><code>if n &gt; 0:\n    print(1)</code></pre>',
        )
        template = TaskTemplate(name='Шаблон для предпросмотра', template_type='homework', is_active=True)
        db.session.add_all([task, template])
        db.session.flush()
        db.session.add(TemplateTask(template_id=template.template_id, task_id=task.task_id, order=1))
        db.session.commit()
        template_id = template.template_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    preview = client.get(f'/assignments/templates/{template_id}')
    assert preview.status_code == 200
    assert 'Уникальное условие предпросмотра'.encode('utf-8') in preview.data
    assert 'Найди и исправь ошибку'.encode('utf-8') in preview.data
    assert b'.template-preview-task-body pre' in preview.data
    assert 'Выбрать этот шаблон'.encode('utf-8') in preview.data
    assert f'/assignments/create?source=template&amp;template_id={template_id}'.encode('utf-8') in preview.data


def test_assignment_distribution_accepts_blank_time_limit_and_manual_mode(app, client, role_users):
    """Пустой лимит времени не должен попадать строкой в integer PostgreSQL."""
    from app import db
    from core.db_models import Assignment, AssignmentTask, Tasks, utc_now

    with app.app_context():
        task = Tasks(task_number=97, content_html='Проверяемая задача', answer='42')
        db.session.add(task)
        db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    response = client.post('/assignments/distribute', json={
        'title': 'Ручная проверка без таймера',
        'type': 'homework',
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
        'time_limit_minutes': '',
        'grading_mode': 'manual',
        'recipientIds': [role_users['student_id']],
        'tasks': [{'task_id': task_id, 'max_score': 1}],
    })
    assert response.status_code == 201, response.get_json()

    with app.app_context():
        assignment = db.session.get(Assignment, response.get_json()['assignment_id'])
        assignment_task = AssignmentTask.query.filter_by(assignment_id=assignment.assignment_id).one()
        assert assignment.time_limit_minutes is None
        assert assignment_task.requires_manual_grading is True


def test_student_can_open_two_task_v2_workflow_and_submit_whole_assignment(app, client, role_users):
    """Две карточки одной работы открываются, сохраняются и сдаются одним ученическим сценарием."""
    from app import db
    from core.db_models import AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        first = Tasks(task_number=101, content_html='<p>Первое задание</p>', answer='42')
        second = Tasks(task_number=102, content_html='<p>Второе задание</p>', answer='7')
        db.session.add_all([first, second])
        db.session.commit()
        first_task_id = first.task_id
        second_task_id = second.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    published = client.post('/assignments/distribute', json={
        'title': 'Две карточки для V2 workspace',
        'type': 'homework',
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
        'recipientIds': [role_users['student_id']],
        'tasks': [
            {'task_id': first_task_id, 'max_score': 1, 'order_index': 1},
            {'task_id': second_task_id, 'max_score': 1, 'order_index': 2},
        ],
    })
    assert published.status_code == 201, published.get_json()

    with app.app_context():
        submission = Submission.query.filter_by(
            assignment_id=published.get_json()['assignment_id'],
            student_id=role_users['student_id'],
        ).one()
        assignment_tasks = AssignmentTask.query.filter_by(assignment_id=submission.assignment_id).order_by(AssignmentTask.order_index).all()
        submission_id = submission.submission_id

    _login_as(client, role_users['student_user_id'], 'student')
    entry = client.get(f'/submissions/{submission_id}', follow_redirects=False)
    assert entry.status_code == 302
    assert '/task-workspace/?context_type=submission_task' in entry.headers['Location']
    assert f'assignment_task_id={assignment_tasks[0].assignment_task_id}' in entry.headers['Location']

    workspace = client.get(entry.headers['Location'])
    assert workspace.status_code == 200
    assert b'id="trainer-arena-view"' in workspace.data
    assert b'data-boostudy-mode="homework"' in workspace.data
    assert b'id="code-editor-textarea"' in workspace.data
    assert b'id="homework-answer-frame"' in workspace.data
    assert f'assignment_task_id={assignment_tasks[1].assignment_task_id}'.encode() in workspace.data

    saved_code = client.post('/task-workspace/api/save', json={
        'context_type': 'submission_task', 'context_id': submission_id,
        'assignment_task_id': assignment_tasks[0].assignment_task_id,
        'code': 'print(42)', 'answer': '42',
    })
    assert saved_code.status_code == 200, saved_code.get_json()
    with app.app_context():
        assert db.session.get(Submission, submission_id).status == 'IN_PROGRESS'

    saved = client.put(f'/submissions/{submission_id}/autosave', json={'answers': [
        {'assignment_task_id': assignment_tasks[1].assignment_task_id, 'value': '7'},
    ]})
    assert saved.status_code == 200, saved.get_json()
    submitted = client.post(f'/submissions/{submission_id}/submit', json={
        'task_times': {str(row.assignment_task_id): 1 for row in assignment_tasks},
    })
    assert submitted.status_code == 200, submitted.get_json()


def test_standard_workspace_renders_real_answer_contract_and_persists_json(app, client, role_users):
    """A standard task preserves its answer contract and the optional code view remains opt-in."""
    from app import db
    from core.db_models import Answer, Assignment, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks(
            task_number=2,
            content_html='<p>Сопоставьте протокол и назначение.</p>',
            answer='A1B2',
            hints=[{'title': 'Направление', 'text': 'Сначала вспомните назначение HTTP.'}],
            attached_files='[{"name":"scheme.png","url":"https://example.test/scheme.png"}]',
            answer_spec={
                'type': 'matching',
                'prompt': 'Сопоставьте элементы двух столбцов.',
                'pairs': [{'key': 'A', 'left': 'HTTP'}, {'key': 'B', 'left': 'DNS'}],
                'options': [{'value': '1', 'label': 'Передача веб-страниц'}, {'value': '2', 'label': 'Имена доменов'}],
                'workspace_modes': ['answer', 'code'],
                'default_workspace_mode': 'answer',
            },
        )
        db.session.add(task)
        db.session.flush()
        assignment = Assignment(title='Стандартная работа', assignment_type='homework', deadline=utc_now() + timedelta(days=1), created_by_id=role_users['tutor_id'], is_active=True)
        db.session.add(assignment)
        db.session.flush()
        assignment_task = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, order_index=0, max_score=1)
        db.session.add(assignment_task)
        db.session.flush()
        submission = Submission(assignment_id=assignment.assignment_id, student_id=role_users['student_id'], status='ASSIGNED')
        db.session.add(submission)
        db.session.commit()
        submission_id = submission.submission_id
        assignment_task_id = assignment_task.assignment_task_id

    _login_as(client, role_users['student_user_id'], 'student')
    page = client.get('/task-workspace/', query_string={
        'context_type': 'submission_task', 'context_id': submission_id, 'assignment_task_id': assignment_task_id,
    })
    assert page.status_code == 200
    assert b'id="trainer-arena-view"' in page.data
    assert b'data-boostudy-mode="homework"' in page.data
    assert b'id="homework-answer-frame"' in page.data

    answer_workspace = client.get('/task-workspace/', query_string={
        'context_type': 'submission_task', 'context_id': submission_id,
        'assignment_task_id': assignment_task_id, 'embedded': 'answer',
    })
    assert answer_workspace.status_code == 200
    assert b'id="tw-standard-workspace-grid"' in answer_workspace.data
    assert 'Сопоставьте протокол и назначение.'.encode('utf-8') in answer_workspace.data
    assert 'Сопоставьте элементы двух столбцов.'.encode('utf-8') in answer_workspace.data
    assert 'Python IDE'.encode('utf-8') in answer_workspace.data
    assert 'Направление'.encode('utf-8') in answer_workspace.data
    assert 'Сначала вспомните назначение HTTP.'.encode('utf-8') in answer_workspace.data
    assert 'scheme.png'.encode('utf-8') in answer_workspace.data

    value = '{"A":"1","B":"2"}'
    saved = client.post('/task-workspace/api/save', json={
        'context_type': 'submission_task', 'context_id': submission_id,
        'assignment_task_id': assignment_task_id, 'code': '', 'answer': value,
    })
    assert saved.status_code == 200, saved.get_json()
    with app.app_context():
        assert Answer.query.filter_by(submission_id=submission_id, assignment_task_id=assignment_task_id).one().value == value


def test_task_bank_is_a_separate_v2_page(app, client, role_users):
    """Банк открывается отдельным V2-экраном и возвращает только на внутренний адрес."""
    _login_as(client, role_users['tutor_id'], 'tutor')

    page = client.get('/task-generator/bank?return_to=/assignments/create?assignment_id=12')
    assert page.status_code == 200
    assert 'Библиотека преподавателя'.encode('utf-8') in page.data
    assert 'В конструктор'.encode('utf-8') in page.data
    assert b'boostudy.assignment-bank.selection.v1' in page.data
    assert b'id="bank-modal"' not in page.data

    unsafe_return = client.get('/task-generator/bank?return_to=https://example.test')
    assert unsafe_return.status_code == 200
    assert b'https://example.test' not in unsafe_return.data


def test_task_bank_detail_is_a_full_v2_page(app, client, role_users):
    from app import db
    from app.models import Course
    from core.db_models import Tasks

    with app.app_context():
        course = Course(title='Банк для полного просмотра', slug='bank-detail-test', is_active=True)
        db.session.add(course)
        db.session.flush()
        task = Tasks(
            course_id=course.id,
            task_number=1,
            content_html='<p>Определите результат.</p><pre><code>print(2 + 2)</code></pre>',
            answer='4',
            bank_origin='imported',
            source_prototype='test/task-bank-detail',
            is_active=True,
        )
        db.session.add(task)
        db.session.commit()
        task_id = task.task_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    page = client.get(f'/task-generator/bank/{task_id}?return_to=/assignments/create')
    assert page.status_code == 200
    assert 'Полный просмотр'.encode('utf-8') in page.data
    assert b'python-keyword' in page.data
    assert b'bank-task-detail' not in page.data
    assert b'id="task-teacher-materials"' in page.data
    assert b'<details id="task-teacher-materials" open' not in page.data
    assert 'Эталон и разбор для преподавателя'.encode('utf-8') in page.data


def test_author_task_is_saved_in_personal_bank_with_files_and_manual_review(app, client, role_users):
    """Авторская задача из единого конструктора сохраняется, назначается и ждёт ручной проверки."""
    from app import db
    from app.models import Course
    from core.db_models import Assignment, AssignmentTask, Tasks, utc_now

    with app.app_context():
        course = Course(title='ЕГЭ информатика — авторские задачи', slug='v2-author-bank', is_active=True)
        db.session.add(course)
        db.session.commit()
        course_id = course.id

    _login_as(client, role_users['tutor_id'], 'tutor')
    created = client.post('/task-generator/bank/create', data={
        'course_id': str(course_id),
        'task_number': '6',
        'content': 'Определите результат работы алгоритма.',
        'starter_code': "print('Привет, BooStudy!')",
        'max_score': '3',
        'manual_grading': 'true',
        'files': [
            (BytesIO(b'example input'), 'input.txt'),
            (BytesIO(b'not-a-real-image-fixture'), 'diagram.png'),
        ],
    }, content_type='multipart/form-data')
    assert created.status_code == 201, created.get_json()
    created_task = created.get_json()['task']
    assert created_task['requires_manual_grading'] is True

    personal_bank = client.get(f'/task-generator/bank/picker/list?exam_course_id={course_id}&only_my=true')
    assert personal_bank.status_code == 200, personal_bank.get_json()
    assert [item['task_id'] for item in personal_bank.get_json()['items']] == [created_task['task_id']]

    with app.app_context():
        task = db.session.get(Tasks, created_task['task_id'])
        assert task.created_by_id == role_users['tutor_id']
        assert task.starter_code == "print('Привет, BooStudy!')"
        assert len(json.loads(task.attached_files)) == 2

    draft = client.post('/assignments/api/create/draft', json={
        'title': 'Авторская задача',
        'assignment_type': 'homework',
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
        'course_id': course_id,
        'tasks': [{
            'task_id': created_task['task_id'], 'max_score': 3,
            'requires_manual_grading': True,
        }],
    })
    assert draft.status_code == 200, draft.get_json()
    draft_id = draft.get_json()['assignment_id']

    published = client.post('/assignments/distribute', json={
        'draft_id': draft_id,
        'title': 'Авторская задача',
        'type': 'homework',
        'recipientIds': [role_users['student_id']],
        'deadline': (utc_now() + timedelta(days=2)).isoformat(),
        'tasks': [{
            'task_id': created_task['task_id'], 'max_score': 3,
            'requires_manual_grading': True,
        }],
    })
    assert published.status_code == 201, published.get_json()

    with app.app_context():
        assignment = db.session.get(Assignment, published.get_json()['assignment_id'])
        assignment_task = AssignmentTask.query.filter_by(assignment_id=assignment.assignment_id).one()
        assert assignment_task.requires_manual_grading is True
        assert assignment_task.max_score == 3


def test_author_task_with_answer_spec_is_persisted_and_editable(app, client, role_users):
    """Конструктор заданий корректно сохраняет answer_spec, подсказки и решение, а также позволяет их обновлять."""
    from app import db
    from app.models import Course
    from core.db_models import Tasks

    with app.app_context():
        course = Course(title='ЕГЭ информатика — спецификации', slug='v2-spec-course', is_active=True)
        db.session.add(course)
        db.session.commit()
        course_id = course.id

    _login_as(client, role_users['tutor_id'], 'tutor')
    matching_spec = {
        'type': 'matching',
        'pairs': [{'key': 'А', 'left': 'Граф 1', 'correct_value': '3'}],
        'options': [{'value': '3', 'label': 'Таблица В'}]
    }
    created = client.post('/task-generator/bank/create', data={
        'course_id': str(course_id),
        'task_number': '1',
        'content': 'Установите соответствие между графом и таблицей.',
        'max_score': '2',
        'answer_spec': json.dumps(matching_spec, ensure_ascii=False),
        'hints': json.dumps([{'text': 'Сравните степени вершин'}]),
        'solution': 'Вершина А имеет степень 3, поэтому соответствует пункту 3.',
    })
    assert created.status_code == 201, created.get_json()
    task_payload = created.get_json()['task']
    task_id = task_payload['task_id']

    assert task_payload['answer_spec'] == matching_spec
    assert task_payload['answer'] == '{"А": "3"}'
    assert task_payload['hints'] == [{'text': 'Сравните степени вершин'}]
    assert task_payload['solution'] == 'Вершина А имеет степень 3, поэтому соответствует пункту 3.'

    # Test updating task via save endpoint
    choice_spec = {
        'type': 'single_choice',
        'options': [{'value': '1', 'label': 'Ответ 1'}, {'value': '2', 'label': 'Ответ 2'}],
        'correct_value': '2'
    }
    updated = client.post(f'/task-generator/bank/{task_id}/save', json={
        'content': 'Выберите один верный вариант.',
        'answer': '2',
        'answer_spec': choice_spec,
        'solution': 'Правильный ответ 2.',
        'max_score': 1,
    })
    assert updated.status_code == 200, updated.get_json()

    with app.app_context():
        t = db.session.get(Tasks, task_id)
        assert t.answer == '2'
        assert t.answer_spec == choice_spec
        assert t.max_score == 1


def test_synthetic_task_revision_persists_its_own_fingerprint(app, client, role_users, monkeypatch):
    """A new synthetic revision stores a fingerprint for its own content, not its source task."""
    from types import SimpleNamespace

    from app import db
    from app.ai_lab.platform_homework import _task_fingerprint
    from app.task_generator import routes as task_routes
    from core.db_models import Tasks

    context_course_id = 9313004
    context_lesson_id = 9313007
    binding = {
        'contract': 'boostudy.synthetic-course-skill.v1',
        'status': 'draft',
        'course_id': context_course_id,
        'course_version': 4,
        'lesson_id': context_lesson_id,
        'skill_id': 'exam-skill:4',
        'topic_code': 'ege.inf.graph.optimal-paths.v1',
        'criterion_id': 'result_check',
        'task_fingerprint': '0' * 64,
    }
    with app.app_context():
        source_task = Tasks(
            task_number=9913,
            content_html='<p>Source condition</p>',
            answer='source-answer',
            answer_spec={
                'type': 'short_answer',
                'grading_mode': 'exact',
                'synthetic_course_skill_binding': binding,
            },
            created_by_id=role_users['tutor_id'],
            bank_category='synthetic_adaptive_draft',
            source_key=f'boostudy.synthetic.adaptive-v1/{context_course_id}/{context_lesson_id}/source',
            max_score=1,
        )
        db.session.add(source_task)
        db.session.commit()
        source_task_id = source_task.task_id

    monkeypatch.setattr(
        task_routes,
        '_resolve_synthetic_task_context',
        lambda course_id, lesson_id: (
            SimpleNamespace(course_id=course_id, current_version=4),
            SimpleNamespace(lesson_id=lesson_id),
        ),
    )
    _login_as(client, role_users['tutor_id'], 'tutor')
    created = client.post('/task-generator/bank/create', data={
        'synthetic_course_id': str(context_course_id),
        'synthetic_lesson_id': str(context_lesson_id),
        'revision_of_task_id': str(source_task_id),
        'task_number': '9913',
        'content': 'Revised condition without a printed answer.',
        'answer': 'revised-answer',
        'answer_spec': json.dumps({'type': 'short_answer', 'grading_mode': 'exact'}),
        'max_score': '1',
    })

    assert created.status_code == 201, created.get_json()
    with app.app_context():
        revised_task = db.session.get(Tasks, created.get_json()['task_id'])
        revised_binding = revised_task.answer_spec['synthetic_course_skill_binding']
        assert revised_binding['task_fingerprint'] == _task_fingerprint(revised_task)
        assert revised_binding['task_fingerprint'] != binding['task_fingerprint']


def test_teacher_can_open_student_file_and_canvas_from_assignment_review(app, client, role_users):
    """Вложения и заметки ученика остаются доступны преподавателю в одном контуре проверки."""
    from app import db
    from core.db_models import Assignment, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks(task_number=9, content_html='<p>Задача с файлом и рисунком</p>', answer=None)
        db.session.add(task)
        db.session.flush()
        assignment = Assignment(
            title='Вложения и рисунок', assignment_type='homework', deadline=utc_now() + timedelta(days=2),
            created_by_id=role_users['tutor_id'], is_active=True,
        )
        db.session.add(assignment)
        db.session.flush()
        assignment_task = AssignmentTask(
            assignment_id=assignment.assignment_id, task_id=task.task_id, order_index=0,
            max_score=1, requires_manual_grading=True,
        )
        db.session.add(assignment_task)
        db.session.flush()
        submission = Submission(assignment_id=assignment.assignment_id, student_id=role_users['student_id'], status='ASSIGNED')
        db.session.add(submission)
        db.session.commit()
        submission_id = submission.submission_id
        assignment_task_id = assignment_task.assignment_task_id
        task_id = task.task_id

    _login_as(client, role_users['student_user_id'], 'student')
    assert client.post(f'/submissions/{submission_id}/start').status_code == 200
    uploaded = client.post(
        f'/submissions/{submission_id}/upload-answer-file',
        data={'assignment_task_id': str(assignment_task_id), 'file': (BytesIO(b'my work'), 'solution.txt')},
        content_type='multipart/form-data',
    )
    assert uploaded.status_code == 200, uploaded.get_json()
    attachment_url = uploaded.get_json()['url']
    saved_canvas = client.post('/api/canvas/save', json={
        'task_id': task_id,
        'context_type': 'submission_task',
        'context_id': submission_id,
        'strokes': [{'color': '#4f46e5', 'width': 3, 'points': [{'x': 10, 'y': 10}, {'x': 20, 'y': 20}]}],
    })
    assert saved_canvas.status_code == 200, saved_canvas.get_json()

    _login_as(client, role_users['tutor_id'], 'tutor')
    assert client.get(attachment_url).status_code == 200
    canvas = client.get(
        f'/api/canvas/view/{role_users["student_user_id"]}',
        query_string={'task_id': task_id, 'context_type': 'submission', 'context_id': submission_id},
    )
    assert canvas.status_code == 200, canvas.get_json()
    assert canvas.get_json()['exists'] is True
    review = client.get(f'/submissions/{submission_id}/grade')
    assert review.status_code == 302
    review_workspace = client.get(review.headers['Location'])
    assert review_workspace.status_code == 200
    assert b'data-boostudy-mode="review"' in review_workspace.data
    assert attachment_url.encode() in review_workspace.data
    assert 'Конспект ученика'.encode('utf-8') in review_workspace.data


def test_strict_timer_prevents_submission_after_time_limit(app, client, role_users):
    """Ограничение времени блокирует сдачу, но не теряет сохранённый ответ ученика."""
    from app import db
    from core.db_models import Answer, Assignment, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks(task_number=4, content_html='<p>Задача с таймером</p>', answer='42')
        db.session.add(task)
        db.session.flush()
        assignment = Assignment(
            title='Строгий таймер', assignment_type='test', deadline=utc_now() + timedelta(days=1),
            time_limit_minutes=1, time_limit_strict=True, created_by_id=role_users['tutor_id'], is_active=True,
        )
        db.session.add(assignment)
        db.session.flush()
        assignment_task = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, order_index=0, max_score=1)
        db.session.add(assignment_task)
        db.session.flush()
        submission = Submission(
            assignment_id=assignment.assignment_id, student_id=role_users['student_id'], status='IN_PROGRESS',
            started_at=utc_now() - timedelta(minutes=2),
        )
        db.session.add(submission)
        db.session.commit()
        submission_id = submission.submission_id
        assignment_task_id = assignment_task.assignment_task_id

    _login_as(client, role_users['student_user_id'], 'student')
    autosaved = client.put(f'/submissions/{submission_id}/autosave', json={
        'answers': [{'assignment_task_id': assignment_task_id, 'value': '42'}],
    })
    assert autosaved.status_code == 200, autosaved.get_json()
    submitted = client.post(f'/submissions/{submission_id}/submit', json={})
    assert submitted.status_code == 403, submitted.get_json()
    with app.app_context():
        answer = Answer.query.filter_by(submission_id=submission_id, assignment_task_id=assignment_task_id).one()
        assert answer.value == '42'


def test_student_saves_answer_without_separate_attempt_mode(app, client, role_users):
    """Обычная работа сохраняет ответ как черновик и не вызывает отдельную сдачу."""
    from app import db
    from core.db_models import Answer, Assignment, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks(task_number=3, content_html='<p>Сохраните ответ</p>', answer='42')
        db.session.add(task)
        db.session.flush()
        assignment = Assignment(
            title='Обычная домашняя работа', assignment_type='homework',
            deadline=utc_now() + timedelta(days=1), created_by_id=role_users['tutor_id'],
            allow_separate_submission=True, attempts_per_task=False, is_active=True,
        )
        db.session.add(assignment)
        db.session.flush()
        assignment_task = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, order_index=0, max_score=1)
        db.session.add(assignment_task)
        db.session.flush()
        submission = Submission(assignment_id=assignment.assignment_id, student_id=role_users['student_id'], status='ASSIGNED')
        db.session.add(submission)
        db.session.commit()
        submission_id = submission.submission_id
        assignment_task_id = assignment_task.assignment_task_id

    _login_as(client, role_users['student_user_id'], 'student')
    saved = client.put(f'/submissions/{submission_id}/autosave', json={
        'answers': [{'assignment_task_id': assignment_task_id, 'value': '42'}],
    })
    assert saved.status_code == 200, saved.get_json()
    assert saved.get_json()['started'] is True
    rejected_separate_submit = client.post(f'/submissions/{submission_id}/submit-task', json={
        'assignment_task_id': assignment_task_id, 'value': '42',
    })
    assert rejected_separate_submit.status_code == 400
    with app.app_context():
        answer = Answer.query.filter_by(submission_id=submission_id, assignment_task_id=assignment_task_id).one()
        assert answer.value == '42'


def test_assignment_detail_renders_canonical_v2_screen(app, client, role_users):
    """Teacher assignment details must not fall back to the legacy detail template."""
    from app import db
    from core.db_models import Assignment, AssignmentTask, Submission, Tasks, utc_now

    with app.app_context():
        task = Tasks.query.order_by(Tasks.task_id.asc()).first()
        if task is None:
            task = Tasks(task_number=1, content_html='V2 detail fixture', answer='42')
            db.session.add(task)
            db.session.commit()
        assignment = Assignment(
            title='V2 detail work',
            assignment_type='homework',
            deadline=utc_now() + timedelta(days=2),
            created_by_id=role_users['tutor_id'],
            is_active=True,
        )
        db.session.add(assignment)
        db.session.flush()
        db.session.add(AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id, order_index=0, max_score=1))
        db.session.add(Submission(assignment_id=assignment.assignment_id, student_id=role_users['student_id'], status='ASSIGNED'))
        db.session.commit()
        assignment_id = assignment.assignment_id

    _login_as(client, role_users['tutor_id'], 'tutor')
    response = client.get(f'/assignments/{assignment_id}')
    assert response.status_code == 200
    assert 'Назад к списку'.encode('utf-8') in response.data
    assert 'Очередь проверки'.encode('utf-8') in response.data
    assert b'/assignments/' + str(assignment_id).encode() + b'/queue' not in response.data
