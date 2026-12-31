"""Translate confirmed family account links into scoped student record IDs."""
from __future__ import annotations

from app.models import FamilyTie, Student, User, db

_LEVELS = {
    'schedule': ('full', 'schedule_only'),
    'learning': ('full',),
    'finance': ('full', 'financial_only'),
    'all': ('full', 'schedule_only', 'financial_only'),
}

_EVENT_AREAS = {
    **dict.fromkeys(('lesson_scheduled', 'lesson_batch_scheduled', 'lesson_rescheduled', 'lesson_cancelled',
                     'lesson_reminder', 'lesson_started', 'lesson_started_student', 'lesson_finished',
                     'lesson_missed', 'lesson_reminder_30', 'lesson_reminder_60'), 'schedule'),
    **dict.fromkeys(('assignment_assigned', 'assignment_deadline', 'assignment_submitted', 'assignment_graded',
                     'assignment_returned', 'homework_submitted', 'homework_checked', 'homework_returned',
                     'lesson_task_graded', 'lesson_task_returned', 'lesson_review_graded',
                     'lesson_review_returned', 'lesson_material_added', 'family_learning_comment'), 'learning'),
    **dict.fromkeys(('lesson_balance_changed', 'low_lessons', 'package_exhausted', 'payment_received',
                     'subscription_expiring', 'package_expiring'), 'finance'),
}
FAMILY_EVENTS = frozenset(('family_link_created', 'family_link_confirmed', 'family_link_updated',
                           'family_link_revoked', 'family_link_removed'))
DIRECT_REQUEST_REPLY_EVENTS = frozenset(('parent_contact_request_resolved', 'lesson_reschedule_resolved'))


def parent_event_area(kind):
    return _EVENT_AREAS.get(str(kind or '').lower())


def parent_event_kinds(area):
    return tuple(kind for kind, target in _EVENT_AREAS.items() if target == area)


def parent_recipient_allowed(parent_id, kind, meta):
    area = parent_event_area(kind)
    if not area or not isinstance(meta, dict):
        return False
    try:
        query = (FamilyTie.query.join(Student, Student.user_id == FamilyTie.student_id)
                 .filter(FamilyTie.parent_id == int(parent_id), FamilyTie.is_confirmed.is_(True),
                         FamilyTie.access_level.in_(_LEVELS[area]), Student.is_active.is_(True)))
        from app.telegram import sandbox_scope
        query = sandbox_scope.scoped(query, Student)
        if sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, int(parent_id)):
            return False
        if meta.get('student_user_id') is not None:
            query = query.filter(FamilyTie.student_id == int(meta['student_user_id']))
        if meta.get('student_id') is not None:
            query = query.filter(Student.student_id == int(meta['student_id']))
        elif meta.get('student_user_id') is None:
            return False
        return query.first() is not None
    except (ValueError, TypeError, OverflowError):
        return False


def parent_student_name(meta):
    """Resolve the already authorized child's name from the platform, not the event text."""
    query = Student.query.filter_by(is_active=True)
    from app.telegram import sandbox_scope
    query = sandbox_scope.scoped(query, Student)
    if meta.get('student_id') is not None:
        query = query.filter(Student.student_id == int(meta['student_id']))
    if meta.get('student_user_id') is not None:
        query = query.filter(Student.user_id == int(meta['student_user_id']))
    student = query.first()
    return student.name if student else None


def parent_students(user, area='all', *, selected=False) -> dict[int, str]:
    """Return Student IDs and access levels. FamilyTie.student_id is a User ID."""
    if not user or not user.is_active or not user.is_parent():
        return {}
    levels = _LEVELS.get(area, ())
    query = (db.session.query(Student.student_id, FamilyTie.access_level)
            .join(FamilyTie, FamilyTie.student_id == Student.user_id)
            .filter(FamilyTie.parent_id == user.id, FamilyTie.is_confirmed.is_(True),
                    FamilyTie.access_level.in_(levels), Student.is_active.is_(True)))
    from app.telegram import sandbox_scope
    rows = sandbox_scope.scoped(query, Student).order_by(Student.student_id).all()
    result = {int(student_id): level for student_id, level in rows}
    selection = getattr(getattr(user, 'profile', None), 'telegram_selected_child_id', None)
    if selected and selection is not None:
        return {int(selection): result[int(selection)]} if int(selection) in result else {}
    return result
