"""Change an owned assignment's deadline through the shared Telegram command layer."""
from datetime import date, datetime

from app.assignments.telegram_builder import _guard
from app.auth.rbac_utils import has_permission
from app.models import Assignment, Submission, db
from app.telegram import sandbox_scope
from app.telegram.assignment_access import authorized_assignment, positive_id
from app.telegram.workspace import WorkspaceError
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_utc_iso_z, parse_local_to_utc, utc_now


def can_edit(user, role, assignment):
    return bool(role in {'teacher', 'tutor'} and assignment and assignment.is_active
                and assignment.created_by_id == user.id and has_permission(user, 'assignment.create'))


def target(user, role, raw_id, *, lock=False):
    _guard(user, role)
    identity = positive_id(raw_id)
    result = authorized_assignment(user, identity, context=role) if identity else None
    if not result or not can_edit(user, role, result[0]):
        raise WorkspaceError('work_not_found', 404)
    assignment = result[0]
    if lock:
        assignment = Assignment.query.filter_by(assignment_id=identity).populate_existing().with_for_update().first()
        if not can_edit(user, role, assignment):
            raise WorkspaceError('work_not_found', 404)
    if sandbox_scope.enabled() and Submission.query.filter(
            Submission.assignment_id == identity, ~Submission.student_id.in_(sandbox_scope.students())).first():
        raise WorkspaceError('work_not_found', 404)
    return assignment


def parse_deadline(user, day, clock, fold=None):
    try:
        if not isinstance(day, str) or not isinstance(clock, str) or len(clock) != 5:
            raise ValueError()
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError()
        datetime.strptime(clock, '%H:%M')
        if fold not in (None, 0, 1, '0', '1') or isinstance(fold, bool):
            raise ValueError()
        value = parse_local_to_utc(day, clock, effective_timezone_name(user), fold=fold, ambiguous_policy='reject')
        if value <= utc_now():
            raise ValueError()
        return value
    except (ValueError, TypeError, OverflowError) as exc:
        raise WorkspaceError('invalid_local_time', 400) from exc


def update(user, role, data):
    assignment = target(user, role, data.get('id'), lock=True)
    if data.get('expected_deadline') != format_utc_iso_z(assignment.deadline):
        raise WorkspaceError('conflict', 409)
    deadline = parse_deadline(user, data.get('date'), data.get('time'), data.get('fold'))
    assignment.deadline = deadline
    db.session.flush()
    return {'id': assignment.assignment_id, 'deadline': format_utc_iso_z(deadline)}
