"""Resolve Telegram assignment details within the current platform role and scope."""
from __future__ import annotations

from app.auth.rbac_utils import get_user_scope, has_permission
from app.models import Assignment, Lesson, Student, Submission, db
from app.telegram.application import _student_ids_for_context, available_contexts, resolve_active_context
from app.telegram.family_access import parent_students


def positive_id(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    try:
        value = int(value)
    except ValueError:
        return None
    return value if 0 < value < 2**63 else None


def authorized_assignment(user, assignment_id, *, submission_id=None, student_id=None, context=None):
    """Return an assignment and its permitted submission, or None for any denied object."""
    assignment_id = positive_id(assignment_id)
    if not user or not user.is_active or not assignment_id or not has_permission(user, 'assignment.view'):
        return None
    if context is not None and context not in available_contexts(user):
        return None
    role = resolve_active_context(user, context)
    from app.telegram import sandbox_scope
    assignment = sandbox_scope.scoped(Assignment.query, Assignment).filter_by(assignment_id=assignment_id).first()
    if not assignment:
        return None

    requested_submission = positive_id(submission_id)
    if submission_id is not None and requested_submission is None:
        return None
    query = Submission.query.filter_by(assignment_id=assignment_id)
    if sandbox_scope.enabled():
        query = query.filter(Submission.student_id.in_(sandbox_scope.students()))
    if requested_submission:
        query = query.filter_by(submission_id=requested_submission)

    if role == 'student':
        student = Student.query.filter_by(user_id=user.id, is_active=True).first()
        sub = query.filter_by(student_id=student.student_id).first() if student else None
        return (assignment, sub, role) if sub else None

    if role == 'parent':
        child_id = positive_id(student_id)
        if not child_id or child_id not in parent_students(user, 'learning'):
            return None
        sub = query.filter_by(student_id=child_id).first()
        return (assignment, sub, role) if sub else None

    if role in {'teacher', 'tutor'}:
        lesson = (sandbox_scope.scoped(Lesson.query, Lesson).filter_by(lesson_id=assignment.lesson_id).first()
                  if assignment.lesson_id else None)
        if assignment.created_by_id != user.id and not (lesson and lesson.teacher_id == user.id):
            return None
        if requested_submission:
            sub = query.filter(Submission.student_id.in_(_student_ids_for_context(user, 'teacher'))).first()
            return (assignment, sub, role) if sub else None
        return assignment, None, role

    if role in {'admin', 'creator'} and get_user_scope(user).get('can_see_all'):
        sub = query.first() if requested_submission else None
        return (assignment, sub, role) if not requested_submission or sub else None
    return None
