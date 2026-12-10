"""Safe, idempotent QA acceptance data audit and classification utilities."""
from __future__ import annotations

from typing import Any

from sqlalchemy import and_, or_

from app.models import db
from core.db_models import Assignment, Enrollment, Lesson, SchoolGroup, Student, Submission, User

EXPLICIT_QA_USERNAMES = {"qa_accept_teacher", "qa_accept_student"}
EXPLICIT_QA_PREFIXES = ("qa_accept_pool_", "qa_pool_")
EXPLICIT_QA_EMAIL_SUFFIX = "@qa.example.invalid"


def is_explicit_qa_seed_user(user: User) -> bool:
    username = (getattr(user, "username", "") or "").strip().lower()
    email = (getattr(user, "email", "") or "").strip().lower()
    return (
        username in EXPLICIT_QA_USERNAMES
        or any(username.startswith(pref) for pref in EXPLICIT_QA_PREFIXES)
        or (email.endswith(EXPLICIT_QA_EMAIL_SUFFIX) and len(email) > len(EXPLICIT_QA_EMAIL_SUFFIX))
    )


def audit_and_classify_qa_data(*, apply: bool = False) -> dict[str, Any]:
    """Audit (dry-run by default) and optionally mark unmistakable QA seed users (`is_qa_pool=True`).

    Real users and ambiguous relationships are never modified automatically.
    """
    all_users = User.query.order_by(User.id.asc()).all()
    explicit_qa_users: list[User] = []
    already_marked_ids: set[int] = set()
    to_mark: list[User] = []
    ambiguous_users: list[dict[str, Any]] = []

    for user in all_users:
        if user.is_qa_pool:
            already_marked_ids.add(user.id)
        if is_explicit_qa_seed_user(user):
            explicit_qa_users.append(user)
            if not user.is_qa_pool:
                to_mark.append(user)
        elif not user.is_qa_pool:
            uname = (user.username or "").strip().lower()
            email = (user.email or "").strip().lower()
            if (
                uname.startswith("qa_")
                or uname.startswith("qa_accept")
                or email.endswith(".invalid")
            ):
                ambiguous_users.append({
                    "user_id": user.id,
                    "username": user.username,
                    "role": user.role,
                    "reason": "qa-like username/email outside explicit acceptance seed",
                })

    if apply and to_mark:
        for user in to_mark:
            user.is_qa_pool = True
        db.session.commit()

    effective_qa_ids = set(already_marked_ids) | {u.id for u in explicit_qa_users}
    if not apply:
        # In dry-run, show both already marked and candidate QA impact
        preview_qa_ids = effective_qa_ids
    else:
        preview_qa_ids = {u.id for u in User.query.filter(User.is_qa_pool.is_(True)).all()}

    qa_student_ids = set()
    if preview_qa_ids:
        qa_student_ids = {
            row[0]
            for row in db.session.query(Student.student_id).filter(Student.user_id.in_(preview_qa_ids)).all()
        }

    # Check mixed enrollments / lessons (real account linked to QA account)
    ambiguous_links: list[dict[str, Any]] = []
    if preview_qa_ids or qa_student_ids:
        mixed_enrollments = Enrollment.query.filter(
            or_(
                and_(Enrollment.tutor_id.in_(preview_qa_ids), ~Enrollment.student_id.in_(qa_student_ids or {-1})),
                and_(~Enrollment.tutor_id.in_(preview_qa_ids or {-1}), Enrollment.student_id.in_(qa_student_ids)),
            )
        ).all()
        for enr in mixed_enrollments:
            ambiguous_links.append({
                "kind": "enrollment",
                "tutor_id": enr.tutor_id,
                "student_id": enr.student_id,
                "reason": "cross-boundary link between QA and non-QA entity",
            })

    lessons_count = 0
    submissions_count = 0
    assignments_count = 0
    groups_count = 0
    if preview_qa_ids or qa_student_ids:
        lessons_count = Lesson.query.filter(
            or_(
                Lesson.teacher_id.in_(preview_qa_ids or {-1}),
                Lesson.student_id.in_(qa_student_ids or {-1}),
            )
        ).count()
        submissions_count = Submission.query.filter(
            Submission.student_id.in_(qa_student_ids or {-1})
        ).count()
        assignments_count = Assignment.query.filter(
            Assignment.created_by_id.in_(preview_qa_ids or {-1})
        ).count()
        groups_count = SchoolGroup.query.filter(
            SchoolGroup.owner_user_id.in_(preview_qa_ids or {-1})
        ).count()

    return {
        "apply": bool(apply),
        "total_users_scanned": len(all_users),
        "already_marked_qa_users": len(already_marked_ids),
        "explicit_qa_candidates": len(explicit_qa_users),
        "newly_marked_users": [{"id": u.id, "username": u.username, "role": u.role} for u in to_mark],
        "newly_marked_count": len(to_mark),
        "derived_impact": {
            "students": len(qa_student_ids),
            "lessons": lessons_count,
            "submissions": submissions_count,
            "assignments": assignments_count,
            "groups": groups_count,
        },
        "ambiguous_users": ambiguous_users,
        "ambiguous_links": ambiguous_links,
    }
