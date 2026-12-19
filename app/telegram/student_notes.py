"""Private student-profile notes for the current mentor's Telegram workspace."""
import re

from app.auth.rbac_utils import has_permission
from app.models import Student, User, db
from app.students.notes_service import NotesConflict, notes_version, write_student_notes
from app.telegram import sandbox_scope
from app.telegram.application import available_contexts
from app.telegram.assignment_access import positive_id
from app.telegram.workspace import WorkspaceError

MAX_LENGTH = 20000


def _student(user, role, raw, *, lock=False):
    sid = positive_id(raw)
    if (not sid or not user or not user.is_active or role not in {'teacher', 'tutor'}
            or role not in available_contexts(user) or not has_permission(user, 'assignment.view')
            or (sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user.id))):
        raise WorkspaceError('student_not_found', 404)
    query = sandbox_scope.scoped(Student.query, Student).filter_by(
        student_id=sid, mentor_id=user.id, is_active=True).populate_existing()
    student = (query.with_for_update() if lock else query).first()
    if not student:
        raise WorkspaceError('student_not_found', 404)
    return student


def read_notes(user, role, student_id):
    student = _student(user, role, student_id)
    text = student.notes or ''
    return {'text': text if len(text) <= MAX_LENGTH else text[:4000],
            'version': notes_version(text), 'can_edit': len(text) <= MAX_LENGTH}


def update_notes(user, role, data):
    student = _student(user, role, data.get('student_id'), lock=True)
    if len(student.notes or '') > MAX_LENGTH:
        raise WorkspaceError('notes_too_long', 409)
    text, version = data.get('text'), data.get('version')
    if (not isinstance(text, str) or len(text) > MAX_LENGTH or not isinstance(version, str)
            or not re.fullmatch(r'[0-9a-f]{64}', version)):
        raise WorkspaceError('invalid_notes', 400)
    try:
        new_version = write_student_notes(student, text.strip() or None, expected_version=version)
    except NotesConflict as exc:
        raise WorkspaceError('notes_changed', 409) from exc
    return {'id': student.student_id, 'version': new_version}
