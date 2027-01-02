"""Centralized user active/blocked lifecycle management & safe avatar resolver (v3.50.0).

Single source of truth for:
- Cascading block/unblock state across Users, Students, TeacherStudent, Enrollments, FamilyTies
  without deleting historical records (lessons, submissions, gradebook entries).
- Idempotent backfill for previously desynchronized records.
- Safe avatar URL resolution (no 404 broken images).
"""
from __future__ import annotations

import logging
import os
from typing import Any

from flask import current_app, has_app_context
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased

from app.models import Enrollment, FamilyTie, Student, TeacherStudent, User, db

logger = logging.getLogger(__name__)


def set_user_active_state(
    user: User,
    is_active: bool,
    *,
    actor_user: User | None = None,
    reason: str | None = None,
    bump_session_version: bool = True,
) -> dict[str, int]:
    """Synchronously apply block/unblock state in the caller's DB transaction.

    Does NOT call db.session.commit() so callers can keep audit logs atomic.
    - When blocking (is_active=False):
        * Users.is_active = False
        * Students.is_active = False (keeps record & history intact)
        * active TeacherStudent.status -> 'archived'
        * active Enrollment.status -> 'archived'
        * confirmed FamilyTie.is_confirmed -> False
    - When unblocking (is_active=True):
        * Users.is_active = True
        * linked Students.is_active = True
        * Leaves TeacherStudent / Enrollment / FamilyTie for admin review (safe restore)
    """
    target_active = bool(is_active)
    uid = int(user.id)
    summary: dict[str, int] = {
        'students_updated': 0,
        'teacher_students_archived': 0,
        'enrollments_archived': 0,
        'family_ties_unconfirmed': 0,
    }

    user.is_active = target_active
    if bump_session_version:
        user.session_version = int(getattr(user, 'session_version', 0) or 0) + 1

    if not target_active:
        summary['students_updated'] = (
            Student.query.filter(
                Student.user_id == uid,
                or_(Student.is_active.is_(True), Student.is_active.is_(None)),
            ).update({Student.is_active: False}, synchronize_session='fetch')
        )
        summary['teacher_students_archived'] = (
            TeacherStudent.query.filter(
                or_(TeacherStudent.student_id == uid, TeacherStudent.teacher_id == uid),
                TeacherStudent.status == 'active',
            ).update({TeacherStudent.status: 'archived'}, synchronize_session='fetch')
        )
        summary['enrollments_archived'] = (
            Enrollment.query.filter(
                or_(Enrollment.student_id == uid, Enrollment.tutor_id == uid),
                Enrollment.status == 'active',
            ).update({Enrollment.status: 'archived'}, synchronize_session='fetch')
        )
        summary['family_ties_unconfirmed'] = (
            FamilyTie.query.filter(
                or_(FamilyTie.student_id == uid, FamilyTie.parent_id == uid),
                FamilyTie.is_confirmed.is_(True),
            ).update({FamilyTie.is_confirmed: False}, synchronize_session='fetch')
        )
    else:
        summary['students_updated'] = (
            Student.query.filter(
                Student.user_id == uid,
                or_(Student.is_active.is_(False), Student.is_active.is_(None)),
            ).update({Student.is_active: True}, synchronize_session='fetch')
        )

    actor_id = getattr(actor_user, 'id', None) if actor_user is not None else None
    logger.info(
        'user_lifecycle.set_user_active_state user_id=%s is_active=%s actor=%s reason=%s summary=%s',
        uid,
        target_active,
        actor_id,
        reason or '',
        summary,
    )
    return summary


def backfill_inactive_user_relations(*, dry_run: bool = False) -> dict[str, Any]:
    """Idempotently align Student, TeacherStudent, Enrollment, FamilyTie with Users.is_active == False."""
    inactive_user_ids = [
        int(uid)
        for (uid,) in db.session.query(User.id).filter(User.is_active.is_(False)).all()
    ]
    before = {
        'inactive_users': len(inactive_user_ids),
        'students_active_but_user_inactive': 0,
        'teacher_students_active_but_user_inactive': 0,
        'enrollments_active_but_user_inactive': 0,
        'family_ties_confirmed_inactive_user': 0,
    }
    if not inactive_user_ids:
        return {'dry_run': dry_run, 'before': before, 'updated': {k: 0 for k in before if k != 'inactive_users'}, 'after': before}

    st_q = Student.query.filter(
        Student.user_id.in_(inactive_user_ids),
        or_(Student.is_active.is_(True), Student.is_active.is_(None)),
    )
    ts_q = TeacherStudent.query.filter(
        or_(TeacherStudent.student_id.in_(inactive_user_ids), TeacherStudent.teacher_id.in_(inactive_user_ids)),
        TeacherStudent.status == 'active',
    )
    enr_q = Enrollment.query.filter(
        or_(Enrollment.student_id.in_(inactive_user_ids), Enrollment.tutor_id.in_(inactive_user_ids)),
        Enrollment.status == 'active',
    )
    ft_q = FamilyTie.query.filter(
        or_(FamilyTie.student_id.in_(inactive_user_ids), FamilyTie.parent_id.in_(inactive_user_ids)),
        FamilyTie.is_confirmed.is_(True),
    )

    before['students_active_but_user_inactive'] = st_q.count()
    before['teacher_students_active_but_user_inactive'] = ts_q.count()
    before['enrollments_active_but_user_inactive'] = enr_q.count()
    before['family_ties_confirmed_inactive_user'] = ft_q.count()

    updated = {
        'students_active_but_user_inactive': 0,
        'teacher_students_active_but_user_inactive': 0,
        'enrollments_active_but_user_inactive': 0,
        'family_ties_confirmed_inactive_user': 0,
    }
    if not dry_run:
        updated['students_active_but_user_inactive'] = st_q.update({Student.is_active: False}, synchronize_session=False)
        updated['teacher_students_active_but_user_inactive'] = ts_q.update({TeacherStudent.status: 'archived'}, synchronize_session=False)
        updated['enrollments_active_but_user_inactive'] = enr_q.update({Enrollment.status: 'archived'}, synchronize_session=False)
        updated['family_ties_confirmed_inactive_user'] = ft_q.update({FamilyTie.is_confirmed: False}, synchronize_session=False)
        db.session.commit()

    after = {
        'inactive_users': len(inactive_user_ids),
        'students_active_but_user_inactive': st_q.count() if not dry_run else before['students_active_but_user_inactive'],
        'teacher_students_active_but_user_inactive': ts_q.count() if not dry_run else before['teacher_students_active_but_user_inactive'],
        'enrollments_active_but_user_inactive': enr_q.count() if not dry_run else before['enrollments_active_but_user_inactive'],
        'family_ties_confirmed_inactive_user': ft_q.count() if not dry_run else before['family_ties_confirmed_inactive_user'],
    }
    return {'dry_run': dry_run, 'before': before, 'updated': updated, 'after': after}


def active_student_exists_filter(query, student_model=Student, *, require_student_active: bool = True):
    """Filter SQLAlchemy query over Student so blocked Users (and inactive Students) are excluded."""
    u_alias = aliased(User)
    blocked_user = exists().where(and_(u_alias.id == student_model.user_id, u_alias.is_active.is_(False)))
    query = query.filter(or_(student_model.user_id.is_(None), ~blocked_user))
    if require_student_active:
        query = query.filter(student_model.is_active.is_(True))
    return query


def collect_existing_avatar_files() -> set[str]:
    """Scan known avatar upload roots and return available filenames."""
    roots: list[str] = []
    if has_app_context():
        av_cfg_root = current_app.config.get('AVATAR_UPLOAD_ROOT')
        if av_cfg_root:
            roots.append(av_cfg_root)
        roots.extend([
            os.path.join(os.path.dirname(current_app.root_path), 'uploads', 'avatars'),
            os.path.join(os.path.dirname(current_app.root_path), 'static', 'uploads', 'avatars'),
            os.path.join(current_app.root_path, 'static', 'uploads', 'avatars'),
            os.path.join(current_app.root_path, 'uploads', 'avatars'),
        ])
    found: set[str] = set()
    for av_root in roots:
        try:
            if av_root and os.path.isdir(av_root):
                found.update(os.listdir(av_root))
        except OSError:
            continue
    return found


def resolve_safe_avatar_url(
    raw_url: str | None,
    *,
    existing_files: set[str] | None = None,
    fallback: str = '',
) -> str:
    """Return raw_url only when asset exists (or is external http/https); otherwise fallback.

    Returning empty string lets templates render crisp initials without any 404 <img> request.
    """
    val = (raw_url or '').strip()
    if not val or 'default-avatar' in val:
        return fallback
    if val.startswith(('http://', 'https://')):
        return val
    if val.startswith('/static/'):
        if has_app_context():
            rel = val[len('/static/'):].split('?', 1)[0]
            abs_p = os.path.join(current_app.static_folder or '', rel)
            if abs_p and os.path.isfile(abs_p):
                return val
            return fallback
        return val
    base_name = os.path.basename(val.split('?', 1)[0])
    if not base_name:
        return fallback
    pool = existing_files if existing_files is not None else collect_existing_avatar_files()
    return val if base_name in pool else fallback


def make_initials(name: str | None, fallback: str = 'У') -> str:
    """Generate 1-2 uppercase initials from a full name."""
    parts = [p.strip() for p in (name or '').split() if p.strip()]
    if not parts:
        return fallback
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[1][0]).upper()
