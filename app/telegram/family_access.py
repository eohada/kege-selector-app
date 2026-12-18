"""Translate confirmed family account links into scoped student record IDs."""
from __future__ import annotations

from app.models import FamilyTie, Student, db

_LEVELS = {
    'schedule': ('full', 'schedule_only'),
    'learning': ('full',),
    'finance': ('full', 'financial_only'),
    'all': ('full', 'schedule_only', 'financial_only'),
}


def parent_students(user, area='all', *, selected=False) -> dict[int, str]:
    """Return Student IDs and access levels. FamilyTie.student_id is a User ID."""
    if not user or not user.is_active or not user.is_parent():
        return {}
    levels = _LEVELS.get(area, ())
    rows = (db.session.query(Student.student_id, FamilyTie.access_level)
            .join(FamilyTie, FamilyTie.student_id == Student.user_id)
            .filter(FamilyTie.parent_id == user.id, FamilyTie.is_confirmed.is_(True),
                    FamilyTie.access_level.in_(levels), Student.is_active.is_(True))
            .order_by(Student.student_id).all())
    result = {int(student_id): level for student_id, level in rows}
    selection = getattr(getattr(user, 'profile', None), 'telegram_selected_child_id', None)
    if selected and selection is not None:
        return {int(selection): result[int(selection)]} if int(selection) in result else {}
    return result
