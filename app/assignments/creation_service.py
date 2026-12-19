"""Shared assignment population. The caller owns validation and the transaction."""

from app.models import AssignmentTask, Submission, Tasks, db
from app.utils.timezone import utc_now


def populate_assignment(assignment, tasks_data, student_ids, *, force_manual_grading=False):
    from app.assignments.routes import _requires_manual_from_template

    rows = []
    for index, data in enumerate(tasks_data):
        task = db.session.get(Tasks, data.get('task_id')) if data.get('task_id') else None
        if not task:
            continue
        attempts = data.get('max_attempts')
        if attempts is not None:
            try:
                attempts = max(1, int(attempts))
            except (TypeError, ValueError):
                attempts = None
        manual = assignment.assignment_type == 'manual_review' or force_manual_grading
        if not manual:
            manual = _requires_manual_from_template(task, bool((task.answer or '').strip()),
                                                     explicit_override=data.get('requires_manual_grading', False))
        row = AssignmentTask(assignment_id=assignment.assignment_id, task_id=task.task_id,
                             order_index=data.get('order', index), max_score=data.get('max_score', 1),
                             max_attempts=attempts, requires_manual_grading=manual)
        db.session.add(row)
        rows.append(row)
    maximum = sum(float(row.max_score or 0) for row in rows)
    for student_id in student_ids:
        db.session.add(Submission(assignment_id=assignment.assignment_id, student_id=student_id,
                                  status='ASSIGNED', assigned_at=utc_now(), max_score=maximum))
    return rows
