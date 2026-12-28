"""Server-side QA/synthetic data isolation and visibility mode helpers.

Real platform users must never see synthetic QA accounts (`User.is_qa_pool=True`)
or their derived entities. Creator/Admin actors default to ``real`` mode and may
explicitly switch between ``real``, ``qa``, and ``all`` views in server session.
QA accounts themselves always operate normally inside their own domain data.
"""
from __future__ import annotations

from flask import session
from flask_login import current_user
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased

from core.db_models import Assignment, Enrollment, Lesson, SchoolGroup, Student, Submission, User

QA_MODE_REAL = "real"
QA_MODE_QA = "qa"
QA_MODE_ALL = "all"
VALID_QA_MODES = (QA_MODE_REAL, QA_MODE_QA, QA_MODE_ALL)

QA_MODE_LABELS = {
    QA_MODE_REAL: "Реальные",
    QA_MODE_QA: "Тестовые",
    QA_MODE_ALL: "Все",
}


def _resolve_actor(actor: User | None = None):
    if actor is not None:
        return actor
    try:
        if getattr(current_user, "is_authenticated", False):
            return current_user
    except Exception:
        return None
    return None


def _is_demo_or_qa_name(value: str | None) -> bool:
    s = str(value or "").strip().lower()
    if not s:
        return False
    return (
        "(qa)" in s
        or "[qa]" in s
        or "(демо)" in s
        or "[демо]" in s
        or "(demo)" in s
        or "[demo]" in s
        or s.startswith("demo_")
        or s.startswith("demo-")
        or s.endswith("_demo")
        or s.endswith("-demo")
        or s == "demo"
    )


def _user_is_qa_or_demo_expr(user_model=User):
    return or_(
        user_model.is_qa_pool.is_(True),
        user_model.is_demo_user.is_(True),
        user_model.username.ilike("demo_%"),
        user_model.username.ilike("demo-%"),
        user_model.username.ilike("%_demo"),
        user_model.username.ilike("%-demo"),
        user_model.username.ilike("demo"),
    )


def _student_name_is_qa_or_demo_expr(student_model=Student):
    return or_(
        student_model.name.ilike("%(QA)%"),
        student_model.name.ilike("%[QA]%"),
        student_model.name.ilike("%(Демо)%"),
        student_model.name.ilike("%[Демо]%"),
        student_model.name.ilike("%(Demo)%"),
        student_model.name.ilike("%[Demo]%"),
        student_model.name.ilike("demo_%"),
        student_model.name.ilike("demo-%"),
        student_model.name.ilike("%_demo"),
        student_model.name.ilike("%-demo"),
        student_model.name.ilike("demo"),
    )


def is_user_qa(user: User | None) -> bool:
    return bool(
        user
        and (
            getattr(user, "is_qa_pool", False)
            or getattr(user, "is_demo_user", False)
            or _is_demo_or_qa_name(getattr(user, "username", None))
        )
    )


def is_student_qa(student: Student | None) -> bool:
    if not student:
        return False
    if _is_demo_or_qa_name(getattr(student, "name", None)):
        return True
    user = getattr(student, "user", None)
    if user is not None:
        return is_user_qa(user)
    uid = getattr(student, "user_id", None)
    if not uid:
        return False
    from app.models import db
    return bool(db.session.query(User.id).filter(User.id == uid, _user_is_qa_or_demo_expr(User)).first())


def is_lesson_qa(lesson: Lesson | None) -> bool:
    if not lesson:
        return False
    teacher = getattr(lesson, "teacher", None)
    if teacher is not None and is_user_qa(teacher):
        return True
    student = getattr(lesson, "student", None)
    if student is not None and is_student_qa(student):
        return True
    tid = getattr(lesson, "teacher_id", None)
    if tid:
        from app.models import db
        if db.session.query(User.id).filter(User.id == tid, _user_is_qa_or_demo_expr(User)).first():
            return True
    return False


def can_toggle_qa_visibility(actor: User | None = None) -> bool:
    """Return True only for real (non-QA-pool) Creator / Admin users."""
    user = _resolve_actor(actor)
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if is_user_qa(user):
        return False
    is_creator = bool(getattr(user, "is_creator", lambda: False)())
    is_admin = bool(getattr(user, "is_admin", lambda: False)())
    role = (getattr(user, "role", "") or "").lower()
    return is_creator or is_admin or role in {"creator", "admin", "chief_admin"}


def get_qa_visibility_mode(actor: User | None = None, explicit_mode: str | None = None) -> str:
    """Resolve effective QA visibility mode ('real' | 'qa' | 'all') server-side."""
    try:
        from app.qa.sandbox_mode import is_sandbox_mode
        if is_sandbox_mode():
            # Inside the isolated sandbox DB every entity is safe sandbox data.
            if explicit_mode is not None:
                cand = str(explicit_mode).strip().lower()
                if cand in VALID_QA_MODES:
                    return cand
            return QA_MODE_ALL
    except Exception:
        pass
    user = _resolve_actor(actor)
    if not user or not getattr(user, "is_authenticated", False):
        return QA_MODE_REAL
    if is_user_qa(user):
        # QA acceptance accounts must continue to function seamlessly inside their own space.
        return QA_MODE_ALL
    if not can_toggle_qa_visibility(user):
        return QA_MODE_REAL

    if explicit_mode is not None:
        cand = str(explicit_mode).strip().lower()
        if cand in VALID_QA_MODES:
            return cand

    try:
        stored = str(session.get("creator_qa_visibility_mode") or QA_MODE_REAL).strip().lower()
        if stored in VALID_QA_MODES:
            return stored
    except RuntimeError:
        # Outside request context (unit service calls without Flask session)
        pass
    return QA_MODE_REAL


def set_qa_visibility_mode(mode: str, actor: User | None = None) -> str:
    """Persist Creator/Admin QA visibility mode in the server session."""
    if not can_toggle_qa_visibility(actor):
        raise PermissionError("Переключение режима тестовых данных доступно только Создателю или Администратору")
    normalized = str(mode or "").strip().lower()
    if normalized not in VALID_QA_MODES:
        raise ValueError("Допустимые режимы: real, qa, all")
    session["creator_qa_visibility_mode"] = normalized
    session.modified = True
    return normalized


def user_qa_clause(mode: str, user_model=User):
    expr = _user_is_qa_or_demo_expr(user_model)
    if mode == QA_MODE_QA:
        return expr
    if mode == QA_MODE_REAL:
        return ~expr
    return None


def apply_user_qa_filter(query, *, actor: User | None = None, explicit_mode: str | None = None, user_model=User):
    mode = get_qa_visibility_mode(actor, explicit_mode=explicit_mode)
    clause = user_qa_clause(mode, user_model=user_model)
    return query.filter(clause) if clause is not None else query


def student_qa_clause(mode: str, student_model=Student):
    if mode == QA_MODE_ALL:
        return None
    u_alias = aliased(User)
    user_is_qa = exists().where(and_(u_alias.id == student_model.user_id, _user_is_qa_or_demo_expr(u_alias)))
    name_is_qa = _student_name_is_qa_or_demo_expr(student_model)
    is_qa_student = or_(name_is_qa, and_(student_model.user_id.isnot(None), user_is_qa))
    if mode == QA_MODE_QA:
        return is_qa_student
    return ~is_qa_student


def apply_student_qa_filter(query, *, actor: User | None = None, explicit_mode: str | None = None, student_model=Student):
    mode = get_qa_visibility_mode(actor, explicit_mode=explicit_mode)
    clause = student_qa_clause(mode, student_model=student_model)
    return query.filter(clause) if clause is not None else query


def lesson_qa_clause(mode: str, lesson_model=Lesson):
    if mode == QA_MODE_ALL:
        return None
    t_alias = aliased(User)
    s_alias = aliased(Student)
    su_alias = aliased(User)
    teacher_is_qa = exists().where(and_(t_alias.id == lesson_model.teacher_id, _user_is_qa_or_demo_expr(t_alias)))
    student_is_qa = exists().where(
        and_(
            s_alias.student_id == lesson_model.student_id,
            or_(
                _student_name_is_qa_or_demo_expr(s_alias),
                exists().where(and_(su_alias.id == s_alias.user_id, _user_is_qa_or_demo_expr(su_alias))),
            ),
        )
    )
    if mode == QA_MODE_QA:
        return or_(teacher_is_qa, student_is_qa)
    return and_(
        or_(lesson_model.teacher_id.is_(None), ~teacher_is_qa),
        or_(lesson_model.student_id.is_(None), ~student_is_qa),
    )


def apply_lesson_qa_filter(query, *, actor: User | None = None, explicit_mode: str | None = None, lesson_model=Lesson):
    mode = get_qa_visibility_mode(actor, explicit_mode=explicit_mode)
    clause = lesson_qa_clause(mode, lesson_model=lesson_model)
    return query.filter(clause) if clause is not None else query


def submission_qa_clause(mode: str, submission_model=Submission):
    if mode == QA_MODE_ALL:
        return None
    s_alias = aliased(Student)
    su_alias = aliased(User)
    student_is_qa = exists().where(
        and_(
            s_alias.student_id == submission_model.student_id,
            s_alias.user_id == su_alias.id,
            su_alias.is_qa_pool.is_(True),
        )
    )
    if mode == QA_MODE_QA:
        return student_is_qa
    return ~student_is_qa


def apply_submission_qa_filter(query, *, actor: User | None = None, explicit_mode: str | None = None, submission_model=Submission):
    mode = get_qa_visibility_mode(actor, explicit_mode=explicit_mode)
    clause = submission_qa_clause(mode, submission_model=submission_model)
    return query.filter(clause) if clause is not None else query


def assignment_qa_clause(mode: str, assignment_model=Assignment):
    if mode == QA_MODE_ALL:
        return None
    u_alias = aliased(User)
    sub_alias = aliased(Submission)
    s_alias = aliased(Student)
    su_alias = aliased(User)
    creator_is_qa = exists().where(and_(u_alias.id == assignment_model.created_by_id, u_alias.is_qa_pool.is_(True)))
    has_qa_sub = exists().where(
        and_(
            sub_alias.assignment_id == assignment_model.assignment_id,
            s_alias.student_id == sub_alias.student_id,
            s_alias.user_id == su_alias.id,
            su_alias.is_qa_pool.is_(True),
        )
    )
    has_real_sub = exists().where(
        and_(
            sub_alias.assignment_id == assignment_model.assignment_id,
            s_alias.student_id == sub_alias.student_id,
            or_(
                s_alias.user_id.is_(None),
                exists().where(and_(su_alias.id == s_alias.user_id, su_alias.is_qa_pool.is_(False))),
            ),
        )
    )
    is_qa_assignment = or_(creator_is_qa, and_(has_qa_sub, ~has_real_sub))
    if mode == QA_MODE_QA:
        return is_qa_assignment
    return ~is_qa_assignment


def apply_assignment_qa_filter(query, *, actor: User | None = None, explicit_mode: str | None = None, assignment_model=Assignment):
    mode = get_qa_visibility_mode(actor, explicit_mode=explicit_mode)
    clause = assignment_qa_clause(mode, assignment_model=assignment_model)
    return query.filter(clause) if clause is not None else query


def apply_active_student_user_filter(query, student_model=Student, *, require_student_active: bool = True):
    """Exclude globally blocked users (User.is_active == False) from student queries."""
    u_alias = aliased(User)
    blocked_user = exists().where(and_(u_alias.id == student_model.user_id, u_alias.is_active.is_(False)))
    query = query.filter(or_(student_model.user_id.is_(None), ~blocked_user))
    if require_student_active:
        query = query.filter(student_model.is_active.is_(True))
    return query


def apply_active_lesson_user_filter(query, lesson_model=Lesson):
    """Exclude lessons linked to globally blocked students or teachers."""
    t_alias = aliased(User)
    s_alias = aliased(Student)
    su_alias = aliased(User)
    blocked_teacher = exists().where(and_(t_alias.id == lesson_model.teacher_id, t_alias.is_active.is_(False)))
    blocked_student = exists().where(
        and_(
            s_alias.student_id == lesson_model.student_id,
            s_alias.user_id == su_alias.id,
            su_alias.is_active.is_(False),
        )
    )
    return query.filter(
        and_(
            or_(lesson_model.teacher_id.is_(None), ~blocked_teacher),
            or_(lesson_model.student_id.is_(None), ~blocked_student),
        )
    )


def group_qa_clause(mode: str, group_model=SchoolGroup):
    if mode == QA_MODE_ALL:
        return None
    from core.db_models import GroupStudent
    u_alias = aliased(User)
    gs_alias = aliased(GroupStudent)
    s_alias = aliased(Student)
    su_alias = aliased(User)

    owner_is_qa = exists().where(and_(u_alias.id == group_model.owner_user_id, _user_is_qa_or_demo_expr(u_alias)))
    title_is_qa = or_(
        group_model.title.ilike('%(QA)%'),
        group_model.title.ilike('%[QA]%'),
        group_model.title.ilike('%(Демо)%'),
        group_model.title.ilike('%[Демо]%'),
        group_model.title.ilike('%(Demo)%'),
        group_model.title.ilike('%[Demo]%'),
    )
    has_qa_member = exists().where(
        and_(
            gs_alias.group_id == group_model.group_id,
            s_alias.student_id == gs_alias.student_id,
            or_(
                _student_name_is_qa_or_demo_expr(s_alias),
                exists().where(and_(su_alias.id == s_alias.user_id, _user_is_qa_or_demo_expr(su_alias))),
            ),
        )
    )
    has_real_member = exists().where(
        and_(
            gs_alias.group_id == group_model.group_id,
            s_alias.student_id == gs_alias.student_id,
            ~_student_name_is_qa_or_demo_expr(s_alias),
            or_(
                s_alias.user_id.is_(None),
                exists().where(and_(su_alias.id == s_alias.user_id, ~_user_is_qa_or_demo_expr(su_alias))),
            ),
        )
    )
    is_qa_group = or_(owner_is_qa, title_is_qa, and_(has_qa_member, ~has_real_member))
    if mode == QA_MODE_QA:
        return is_qa_group
    return ~is_qa_group


def apply_group_qa_filter(query, *, actor: User | None = None, explicit_mode: str | None = None, group_model=SchoolGroup):
    mode = get_qa_visibility_mode(actor, explicit_mode=explicit_mode)
    clause = group_qa_clause(mode, group_model=group_model)
    return query.filter(clause) if clause is not None else query
