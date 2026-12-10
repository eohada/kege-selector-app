"""Safe, idempotent QA acceptance data audit and classification utilities."""
from __future__ import annotations

from typing import Any

from sqlalchemy import and_, or_

from app.models import db
from core.db_models import Assignment, Enrollment, Lesson, SchoolGroup, Student, Submission, User

EXPLICIT_QA_USERNAMES = {"qa_accept_teacher", "qa_accept_student"}
EXPLICIT_QA_PREFIXES = ("qa_accept_pool_",)
EXPLICIT_QA_EMAIL_SUFFIX = "@qa.example.invalid"
QA_LOCAL_EMAIL_SUFFIX = "@qa.local"
KNOWN_LOCAL_POOL_QA_USERNAMES = {
    "qa_pool_teacher_1",
    "qa_pool_admin_2",
    "qa_pool_chief_tester_2",
    "qa_pool_chief_tester_3",
    "qa_pool_student_4",
    "qa_pool_tester_2",
    "qa_pool_tester_3",
}


def is_explicit_qa_seed_user(user: User) -> bool:
    """Return True only for unmistakable acceptance seeds (never qa_temp_* or ambiguous prefix guesses)."""
    username = (getattr(user, "username", "") or "").strip().lower()
    email = (getattr(user, "email", "") or "").strip().lower()
    if username.startswith("qa_temp_"):
        return False
    if username in EXPLICIT_QA_USERNAMES or any(username.startswith(pref) for pref in EXPLICIT_QA_PREFIXES):
        return True
    if email.endswith(EXPLICIT_QA_EMAIL_SUFFIX) and len(email) > len(EXPLICIT_QA_EMAIL_SUFFIX):
        return True
    if (
        email.endswith(QA_LOCAL_EMAIL_SUFFIX)
        and len(email) > len(QA_LOCAL_EMAIL_SUFFIX)
        and username.startswith(("qa_pool_", "qa_accept"))
    ):
        return True
    return False


def has_corroborated_pool_provenance(
    user: User,
    *,
    non_qa_user_ids: set[int] | None = None,
    student_by_user_id: dict[int, int] | None = None,
) -> tuple[bool, str | None]:
    """Verify multi-signal provenance for documented pool accounts outside `@qa.local`/`@qa.example.invalid`.

    Username prefix alone is never sufficient: the account must match the documented
    pool manifest (`KNOWN_LOCAL_POOL_QA_USERNAMES`), have never logged in (`last_login is None`),
    have no Telegram identity attached, and have zero real-world activity/relationships.
    """
    username = (getattr(user, "username", "") or "").strip().lower()
    if username not in KNOWN_LOCAL_POOL_QA_USERNAMES:
        return False, "qa-like username/email outside explicit acceptance seed"

    if getattr(user, "last_login", None) is not None:
        return False, "known pool username has login history; manual verification required"
    if getattr(user, "telegram_id", None) is not None or getattr(user, "telegram_chat_id", None) is not None:
        return False, "known pool username has linked Telegram; manual verification required"
    if bool(getattr(user, "is_demo_user", False)):
        return False, "known pool username is marked is_demo_user"

    student_id = (student_by_user_id or {}).get(user.id)
    has_enrollments = Enrollment.query.filter(
        or_(
            Enrollment.tutor_id == user.id,
            Enrollment.student_id == user.id,
        )
    ).count() > 0
    has_lessons = Lesson.query.filter(
        or_(
            Lesson.teacher_id == user.id,
            Lesson.student_id == (student_id or -1),
        )
    ).count() > 0
    has_submissions = bool(student_id and Submission.query.filter(Submission.student_id == student_id).count() > 0)
    if has_enrollments or has_lessons or has_submissions:
        return False, "known pool username has non-empty educational history; manual verification required"

    return True, None


def audit_and_classify_qa_data(*, apply: bool = False) -> dict[str, Any]:
    """Audit (dry-run by default) and optionally mark unmistakable QA seed users (`is_qa_pool=True`).

    Real users and ambiguous relationships are never modified automatically.
    """
    all_users = User.query.order_by(User.id.asc()).all()
    student_by_user_id = {
        row[0]: row[1]
        for row in db.session.query(Student.user_id, Student.student_id)
        .filter(Student.user_id.isnot(None))
        .all()
    }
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
            if uname in KNOWN_LOCAL_POOL_QA_USERNAMES:
                ok, reason = has_corroborated_pool_provenance(
                    user,
                    student_by_user_id=student_by_user_id,
                )
                if ok:
                    explicit_qa_users.append(user)
                    to_mark.append(user)
                else:
                    ambiguous_users.append({
                        "user_id": user.id,
                        "username": user.username,
                        "email": user.email,
                        "role": user.role,
                        "reason": reason,
                    })
            elif (
                uname.startswith("qa_")
                or uname.startswith("qa_accept")
                or email.endswith(".invalid")
            ):
                ambiguous_users.append({
                    "user_id": user.id,
                    "username": user.username,
                    "email": user.email,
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

    # Check mixed enrollments / lessons (real account linked to QA account; Enrollment.student_id is User.id)
    ambiguous_links: list[dict[str, Any]] = []
    if preview_qa_ids:
        mixed_enrollments = Enrollment.query.filter(
            or_(
                and_(Enrollment.tutor_id.in_(preview_qa_ids), ~Enrollment.student_id.in_(preview_qa_ids)),
                and_(~Enrollment.tutor_id.in_(preview_qa_ids), Enrollment.student_id.in_(preview_qa_ids)),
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
