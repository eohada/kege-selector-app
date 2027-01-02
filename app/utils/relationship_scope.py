from __future__ import annotations

"""Shared helpers for role- and relationship-based access.

These helpers centralize how we resolve parent/child and tutor/student
relationships so routes, notifications and dashboards use the same rules.
"""

from typing import Iterable

from app.models import db, FamilyTie, Enrollment, User


def _resolve_active_user(user: User | None) -> User | None:
    """Return a request-session user when Flask-Login holds a detached one."""
    if not user:
        return None
    state = getattr(user, '_sa_instance_state', None)
    if state is not None and state.detached and state.identity:
        return db.session.get(User, state.identity[0])
    return user


def get_user_roles(user: User | None) -> set[str]:
    user = _resolve_active_user(user)
    if not user:
        return set()
    user_id = getattr(user, 'id', None)
    cache = None
    if user_id is not None:
        try:
            from flask import g, has_request_context
            if has_request_context():
                cache = getattr(g, '_boo_user_roles_cache', None)
                if cache is None:
                    cache = {}
                    g._boo_user_roles_cache = cache
                cached = cache.get(int(user_id))
                if cached is not None:
                    return set(cached)
        except Exception:
            cache = None
    try:
        roles = user.roles() if callable(getattr(user, 'roles', None)) else []
        result = {str(r).strip() for r in roles if r}
    except Exception:
        role = getattr(user, 'role', None)
        result = {str(role).strip()} if role else set()
    if cache is not None and user_id is not None:
        try:
            cache[int(user_id)] = frozenset(result)
        except Exception:
            pass
    return result


def is_creator_or_admin(user: User | None) -> bool:
    roles = get_user_roles(user)
    return bool({'creator', 'chief_admin', 'admin'} & roles)


def get_confirmed_family_ties_for_parent(parent_id: int, *, include_inactive: bool = False) -> list[FamilyTie]:
    query = FamilyTie.query.filter_by(parent_id=parent_id, is_confirmed=True)
    if not include_inactive:
        from sqlalchemy import and_, exists
        from sqlalchemy.orm import aliased
        su = aliased(User)
        pu = aliased(User)
        query = query.filter(
            exists().where(and_(pu.id == FamilyTie.parent_id, pu.is_active.is_(True))),
            exists().where(and_(su.id == FamilyTie.student_id, su.is_active.is_(True))),
        )
    return query.order_by(FamilyTie.created_at.asc(), FamilyTie.tie_id.asc()).all()


def get_family_ties_for_parent(parent_id: int, *, include_pending: bool = False, include_inactive: bool = False) -> list[FamilyTie]:
    query = FamilyTie.query.filter_by(parent_id=parent_id)
    if not include_pending:
        query = query.filter_by(is_confirmed=True)
    if not include_inactive:
        from sqlalchemy import and_, exists
        from sqlalchemy.orm import aliased
        su = aliased(User)
        query = query.filter(exists().where(and_(su.id == FamilyTie.student_id, su.is_active.is_(True))))
    return query.order_by(FamilyTie.created_at.asc(), FamilyTie.tie_id.asc()).all()


def get_family_tie_between(parent_id: int, student_id: int, *, include_pending: bool = True) -> FamilyTie | None:
    query = FamilyTie.query.filter_by(parent_id=parent_id, student_id=student_id)
    if not include_pending:
        query = query.filter_by(is_confirmed=True)
    return query.order_by(FamilyTie.created_at.asc(), FamilyTie.tie_id.asc()).first()


def get_confirmed_student_user_ids_for_parent(parent_id: int, *, include_inactive: bool = False) -> list[int]:
    return [tie.student_id for tie in get_confirmed_family_ties_for_parent(parent_id, include_inactive=include_inactive) if tie.student_id]


def get_family_ties_for_student(student_user_id: int, *, include_pending: bool = False, include_inactive: bool = False) -> list[FamilyTie]:
    query = FamilyTie.query.filter_by(student_id=student_user_id)
    if not include_pending:
        query = query.filter_by(is_confirmed=True)
    if not include_inactive:
        from sqlalchemy import and_, exists
        from sqlalchemy.orm import aliased
        pu = aliased(User)
        query = query.filter(exists().where(and_(pu.id == FamilyTie.parent_id, pu.is_active.is_(True))))
    return query.order_by(FamilyTie.created_at.asc(), FamilyTie.tie_id.asc()).all()


def get_all_family_ties() -> list[FamilyTie]:
    return FamilyTie.query.order_by(FamilyTie.created_at.asc(), FamilyTie.tie_id.asc()).all()


def get_family_tie_by_id(tie_id: int) -> FamilyTie | None:
    return FamilyTie.query.filter_by(tie_id=tie_id).first()


def remove_family_ties_for_parent(parent_id: int) -> list[FamilyTie]:
    ties = get_family_ties_for_parent(parent_id, include_pending=True)
    for tie in ties:
        db.session.delete(tie)
    return ties


def remove_family_ties_for_student(student_user_id: int) -> list[FamilyTie]:
    ties = get_family_ties_for_student(student_user_id, include_pending=True)
    for tie in ties:
        db.session.delete(tie)
    return ties


def get_parent_user_ids_for_student(student_user_id: int, *, include_inactive: bool = False) -> list[int]:
    return [tie.parent_id for tie in get_family_ties_for_student(student_user_id, include_inactive=include_inactive) if tie.parent_id]


PARENT_ACCESS_AREAS = {
    'full': {'learning', 'schedule', 'finance'},
    'financial_only': {'finance'},
    'schedule_only': {'schedule'},
}


def get_parent_tie_access_level(parent_id: int, student_user_id: int) -> str | None:
    """Return confirmed FamilyTie.access_level for (parent_id, student_user_id), or None."""
    if not parent_id or not student_user_id:
        return None
    tie = get_family_tie_between(int(parent_id), int(student_user_id), include_pending=False)
    if not tie:
        return None
    return (tie.access_level or 'full').strip().lower()


def parent_can_access_area(parent_id: int, student_user_id: int, area: str) -> bool:
    """Check whether confirmed parent tie allows access to a given area: learning | schedule | finance."""
    level = get_parent_tie_access_level(parent_id, student_user_id)
    if not level:
        return False
    allowed = PARENT_ACCESS_AREAS.get(level, PARENT_ACCESS_AREAS['full'])
    return area in allowed


def get_confirmed_family_ties_for_parent_area(parent_id: int, area: str) -> list[FamilyTie]:
    """Return confirmed FamilyTies for parent filtered by access_level area."""
    result = []
    for tie in get_confirmed_family_ties_for_parent(int(parent_id)):
        level = (tie.access_level or 'full').strip().lower()
        if area in PARENT_ACCESS_AREAS.get(level, PARENT_ACCESS_AREAS['full']):
            result.append(tie)
    return result


def get_student_user_ids_for_tutor(tutor_id: int, *, include_inactive: bool = False) -> list[int]:
    """Возвращает строго Users.id учеников, привязанных к преподавателю.

    По умолчанию (include_inactive=False) гарантированно исключает заблокированных Users
    и неактивных Students / архивные группы.
    """
    visible: set[int] = set()
    try:
        from sqlalchemy import and_, exists, or_
        from sqlalchemy.orm import aliased
        from app.models import Enrollment, Student, User, SchoolGroup, GroupStudent, TeacherStudent

        ts_q = TeacherStudent.query.filter(
            TeacherStudent.teacher_id == tutor_id,
            TeacherStudent.status == 'active',
        )
        if not include_inactive:
            u_ts = aliased(User)
            ts_q = ts_q.filter(exists().where(and_(u_ts.id == TeacherStudent.student_id, u_ts.is_active.is_(True))))
        for ts in ts_q.all():
            if ts.student_id:
                visible.add(int(ts.student_id))

        enr_q = Enrollment.query.filter(
            Enrollment.tutor_id == tutor_id,
            Enrollment.status == 'active' if not include_inactive else Enrollment.status.notin_(('archived', 'transferred', 'cancelled')),
        )
        if not include_inactive:
            u_enr = aliased(User)
            enr_q = enr_q.filter(exists().where(and_(u_enr.id == Enrollment.student_id, u_enr.is_active.is_(True))))
        for e in enr_q.all():
            if e.student_id:
                visible.add(int(e.student_id))

        st_q = Student.query.filter(Student.mentor_id == tutor_id)
        if not include_inactive:
            u_st = aliased(User)
            st_q = st_q.filter(
                Student.is_active.is_(True),
                or_(
                    Student.user_id.is_(None),
                    exists().where(and_(u_st.id == Student.user_id, u_st.is_active.is_(True))),
                ),
            )
        for s in st_q.all():
            if s.user_id:
                visible.add(int(s.user_id))

        if hasattr(User, 'teacher_id'):
            ut_q = User.query.filter(
                User.role.in_(['student', 'STUDENT']),
                getattr(User, 'teacher_id') == tutor_id,
            )
            if not include_inactive:
                ut_q = ut_q.filter(User.is_active.is_(True))
            for u in ut_q.all():
                visible.add(int(u.id))

        g_q = SchoolGroup.query.filter(
            (SchoolGroup.owner_user_id == tutor_id) | (getattr(SchoolGroup, 'teacher_id', None) == tutor_id)
        )
        if not include_inactive:
            g_q = g_q.filter(SchoolGroup.status == 'active')
        groups = g_q.all()
        group_ids = [g.group_id for g in groups if hasattr(g, 'group_id')]
        if group_ids:
            group_students = GroupStudent.query.filter(GroupStudent.group_id.in_(group_ids)).all()
            for gs in group_students:
                st = gs.student
                if st and st.user_id:
                    if not include_inactive:
                        if st.is_active is False:
                            continue
                        if getattr(st, 'user', None) is not None and st.user.is_active is False:
                            continue
                    visible.add(int(st.user_id))

        if not include_inactive and visible:
            # Final authoritative pass against Users.is_active and Students.is_active
            blocked_uids = {
                int(uid)
                for (uid,) in db.session.query(User.id).filter(
                    User.id.in_(list(visible)),
                    User.is_active.is_(False),
                ).all()
            }
            inactive_st_uids = {
                int(uid)
                for (uid,) in db.session.query(Student.user_id).filter(
                    Student.user_id.in_(list(visible)),
                    Student.is_active.is_(False),
                ).all()
                if uid is not None
            }
            visible -= blocked_uids
            visible -= inactive_st_uids
    except Exception as ex:
        import logging
        logging.getLogger('boostudy').warning(f"Error in get_student_user_ids_for_tutor({tutor_id}): {ex}")

    return sorted(visible)


def get_student_pk_ids_for_tutor(tutor_id: int, *, include_inactive: bool = False) -> list[int]:
    """Возвращает строго Students.student_id (PK таблицы Students), привязанных к преподавателю."""
    pk_ids: set[int] = set()
    try:
        from sqlalchemy import and_, exists, or_
        from sqlalchemy.orm import aliased
        from app.models import Student, SchoolGroup, GroupStudent, User
        user_ids = get_student_user_ids_for_tutor(tutor_id, include_inactive=include_inactive)

        def _apply_active(q):
            if include_inactive:
                return q
            u_alias = aliased(User)
            return q.filter(
                Student.is_active.is_(True),
                or_(
                    Student.user_id.is_(None),
                    exists().where(and_(u_alias.id == Student.user_id, u_alias.is_active.is_(True))),
                ),
            )

        if user_ids:
            rows = _apply_active(db.session.query(Student.student_id).filter(Student.user_id.in_(user_ids))).all()
            for (sid,) in rows:
                if sid is not None:
                    pk_ids.add(int(sid))

        mentor_rows = _apply_active(db.session.query(Student.student_id).filter(Student.mentor_id == tutor_id)).all()
        for (sid,) in mentor_rows:
            if sid is not None:
                pk_ids.add(int(sid))

        g_q = SchoolGroup.query.filter(
            (SchoolGroup.owner_user_id == tutor_id) | (getattr(SchoolGroup, 'teacher_id', None) == tutor_id)
        )
        if not include_inactive:
            g_q = g_q.filter(SchoolGroup.status == 'active')
        groups = g_q.all()
        group_ids = [g.group_id for g in groups if hasattr(g, 'group_id')]
        if group_ids:
            gs_q = db.session.query(GroupStudent.student_id).join(
                Student, Student.student_id == GroupStudent.student_id
            ).filter(GroupStudent.group_id.in_(group_ids))
            for (sid,) in _apply_active(gs_q).all():
                if sid is not None:
                    pk_ids.add(int(sid))
    except Exception as ex:
        import logging
        logging.getLogger('boostudy').warning(f"Error in get_student_pk_ids_for_tutor({tutor_id}): {ex}")

    return sorted(pk_ids)


def teacher_has_student(teacher_id: int, student_user_id: int) -> bool:
    """Проверяет, привязан ли данный ученик к преподавателю."""
    if not teacher_id or not student_user_id:
        return False
    user_ids = get_student_user_ids_for_tutor(teacher_id)
    return int(student_user_id) in user_ids


def parent_has_student(parent_id: int, student_user_id: int) -> bool:
    """Проверяет, привязан ли данный ученик к родителю."""
    if not parent_id or not student_user_id:
        return False
    tie = get_family_tie_between(parent_id, student_user_id, include_pending=False)
    return tie is not None


def get_visible_student_ids_for_user(user: User | None, *, include_inactive: bool = False) -> list[int]:
    """Возвращает строго Users.id видимых пользователю учеников."""
    user = _resolve_active_user(user)
    if not user:
        return []
    if is_creator_or_admin(user) or getattr(user, 'is_chief_tester', lambda: False)():
        return []

    visible: set[int] = set()
    if getattr(user, 'is_tutor', lambda: False)():
        visible.update(get_student_user_ids_for_tutor(int(user.id), include_inactive=include_inactive))
    if getattr(user, 'is_parent', lambda: False)():
        visible.update(get_confirmed_student_user_ids_for_parent(int(user.id), include_inactive=include_inactive))
    if getattr(user, 'is_student', lambda: False)():
        if include_inactive or getattr(user, 'is_active', True) is not False:
            visible.add(int(user.id))
    return sorted(visible)


def get_visible_student_pk_ids_for_user(user: User | None, *, include_inactive: bool = False) -> list[int]:
    """Возвращает строго Students.student_id (PK) видимых пользователю учеников."""
    user = _resolve_active_user(user)
    if not user:
        return []
    if is_creator_or_admin(user) or getattr(user, 'is_chief_tester', lambda: False)():
        return []

    pk_ids: set[int] = set()
    try:
        from sqlalchemy import and_, exists, or_
        from sqlalchemy.orm import aliased
        from core.db_models import Student

        def _active_st(q):
            if include_inactive:
                return q
            u_alias = aliased(User)
            return q.filter(
                Student.is_active.is_(True),
                or_(
                    Student.user_id.is_(None),
                    exists().where(and_(u_alias.id == Student.user_id, u_alias.is_active.is_(True))),
                ),
            )

        if getattr(user, 'is_tutor', lambda: False)():
            pk_ids.update(get_student_pk_ids_for_tutor(int(user.id), include_inactive=include_inactive))
        if getattr(user, 'is_parent', lambda: False)():
            parent_uids = get_confirmed_student_user_ids_for_parent(int(user.id), include_inactive=include_inactive)
            if parent_uids:
                rows = _active_st(db.session.query(Student.student_id).filter(Student.user_id.in_(parent_uids))).all()
                for (sid,) in rows:
                    if sid is not None:
                        pk_ids.add(int(sid))
        if getattr(user, 'is_student', lambda: False)():
            rows = _active_st(db.session.query(Student.student_id).filter(Student.user_id == int(user.id))).all()
            for (sid,) in rows:
                if sid is not None:
                    pk_ids.add(int(sid))
    except Exception as ex:
        import logging
        logging.getLogger('boostudy').warning(f"Error in get_visible_student_pk_ids_for_user: {ex}")
    return sorted(pk_ids)


def can_user_access_student(user: User | None, student_user_id: int | None = None, student_platform_id: int | str | None = None) -> bool:
    user = _resolve_active_user(user)
    if not user or (student_user_id is None and student_platform_id is None):
        return False
    if is_creator_or_admin(user) or getattr(user, 'is_chief_tester', lambda: False)():
        return True
    visible_user_ids = set(get_visible_student_ids_for_user(user))
    if student_user_id is not None and int(student_user_id) in visible_user_ids:
        return True
    if student_platform_id is not None:
        visible_pk_ids = set(get_visible_student_pk_ids_for_user(user))
        try:
            sid = int(student_platform_id)
            if sid in visible_pk_ids:
                return True
        except Exception:
            pass
        try:
            from core.db_models import Student
            st = None
            try:
                sid_int = int(student_platform_id)
                st = Student.query.filter(
                    (Student.student_id == sid_int) | (Student.platform_id == str(student_platform_id))
                ).first()
            except (TypeError, ValueError):
                st = Student.query.filter(Student.platform_id == str(student_platform_id)).first()
            if st and (
                (st.user_id is not None and int(st.user_id) in visible_user_ids)
                or (st.student_id is not None and int(st.student_id) in visible_pk_ids)
            ):
                return True
        except Exception:
            pass
    return False


def get_family_tie_status_label(tie: FamilyTie | None) -> str:
    if not tie:
        return '—'
    return 'Подтверждена' if tie.is_confirmed else 'Ожидает подтверждения'
