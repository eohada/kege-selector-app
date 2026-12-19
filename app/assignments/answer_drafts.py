"""Shared student answer draft validation; transaction owned by the caller."""
from __future__ import annotations

import json

from app.models import Answer, AssignmentTask, Student, Submission, db
from app.assignments.submission_lifecycle_service import normalize_legacy_status, transition_submission_status
from app.utils.timezone import utc_now


class DraftError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def owned_submission(actor, submission_id):
    student = Student.query.filter_by(user_id=actor.id, is_active=True).first()
    submission = Submission.query.filter_by(submission_id=submission_id).with_for_update().first()
    if not student or not submission or submission.student_id != student.student_id:
        raise DraftError('Доступ запрещён.', 403)
    if not submission.assignment or not submission.assignment.is_active:
        raise DraftError('Задание архивировано.', 403)
    return submission


def start_submission(submission):
    from app.assignments.routes import _submission_hard_deadline_blocks
    if normalize_legacy_status(submission.status) != 'ASSIGNED':
        raise DraftError('Работа уже начата или сдана.', 409)
    now = utc_now()
    if _submission_hard_deadline_blocks(submission, submission.assignment, now):
        raise DraftError('Срок выполнения работы истёк.', 403)
    transition_submission_status(submission, 'IN_PROGRESS')
    submission.started_at = now


def save_answers(submission, values):
    from app.assignments.routes import _can_student_edit_submission_task
    status = normalize_legacy_status(submission.status)
    if status not in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED'}:
        raise DraftError('Нельзя сохранять ответы для этой работы.', 409)
    if not isinstance(values, dict) or len(values) > 200:
        raise DraftError('Некорректный список ответов.')
    tasks = {t.assignment_task_id: t for t in submission.assignment.tasks}
    cleaned = {}
    for raw_id, value in values.items():
        try:
            task_id = int(raw_id)
        except (ValueError, TypeError):
            raise DraftError('Некорректное задание.')
        if task_id not in tasks:
            raise DraftError('Задание не входит в эту работу.', 404)
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        if not isinstance(value, str) or len(value) > 100_000:
            raise DraftError('Ответ слишком длинный или имеет неверный формат.')
        cleaned[task_id] = value
    if status == 'ASSIGNED' and cleaned:
        start_submission(submission)
    if any(not _can_student_edit_submission_task(submission, tid) for tid in cleaned):
        raise DraftError('Это задание недоступно для редактирования.', 403)
    answers = {a.assignment_task_id: a for a in submission.answers}
    for task_id, value in cleaned.items():
        answer = answers.get(task_id)
        if not answer:
            answer = Answer(submission_id=submission.submission_id, assignment_task_id=task_id,
                            max_score=tasks[task_id].max_score)
            db.session.add(answer)
        answer.value, answer.updated_at = value, utc_now()
