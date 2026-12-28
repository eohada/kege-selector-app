"""Idempotent impersonation QA pool manager (strictly qa_pool_* accounts, never real users)."""
from __future__ import annotations

import logging
import secrets
from typing import Any

from werkzeug.security import generate_password_hash

from core.db_models import FamilyTie, Student, User, db

logger = logging.getLogger(__name__)

# All non-creator platform roles included in the Alt+I impersonation pool.
# `creator` is strictly excluded for account immunity.
POOL_ROLES: tuple[dict[str, str], ...] = (
    {"role": "student", "label": "Ученик", "icon": "ph-student", "accent": "blue"},
    {"role": "tutor", "label": "Репетитор", "icon": "ph-chalkboard-teacher", "accent": "indigo"},
    {"role": "teacher", "label": "Преподаватель", "icon": "ph-presentation-chart", "accent": "violet"},
    {"role": "parent", "label": "Родитель", "icon": "ph-users-three", "accent": "amber"},
    {"role": "tester", "label": "Тестировщик", "icon": "ph-bug", "accent": "emerald"},
    {"role": "chief_tester", "label": "Главный тестировщик", "icon": "ph-shield-check", "accent": "teal"},
    {"role": "designer", "label": "Дизайнер", "icon": "ph-paint-brush", "accent": "pink"},
    {"role": "auditor", "label": "Аудитор", "icon": "ph-magnifying-glass", "accent": "slate"},
    {"role": "admin", "label": "Администратор", "icon": "ph-shield-star", "accent": "rose"},
    {"role": "chief_admin", "label": "Главный администратор", "icon": "ph-crown", "accent": "red"},
)

POOL_ROLE_NAMES: frozenset[str] = frozenset(item["role"] for item in POOL_ROLES)


def is_pool_user(user: Any) -> bool:
    """Return True strictly for dedicated synthetic qa_pool_* accounts."""
    if not user:
        return False
    username = str(getattr(user, "username", "") or "").lower()
    if username == "creator":
        return False
    return bool(getattr(user, "is_qa_pool", False)) and username.startswith("qa_pool_")


def _ensure_student_profile(user: User, display_name: str) -> Student:
    st = Student.query.filter_by(user_id=user.id).first()
    if st is None:
        st = Student(user_id=user.id, name=display_name, is_active=True)
        db.session.add(st)
        db.session.flush()
    else:
        if not st.is_active:
            st.is_active = True
        if not st.name:
            st.name = display_name
    return st


def _ensure_parent_link(parent_user: User, student_user: User | None) -> None:
    if not student_user:
        return
    tie = FamilyTie.query.filter_by(parent_id=parent_user.id, student_id=student_user.id).first()
    if tie is None:
        tie = FamilyTie(parent_id=parent_user.id, student_id=student_user.id, is_confirmed=True)
        db.session.add(tie)
    elif not tie.is_confirmed:
        tie.is_confirmed = True


def _ensure_user_role_row(user: User, role: str) -> None:
    try:
        from core.db_models import UserRole

        existing = UserRole.query.filter_by(user_id=user.id, role=role).first()
        if existing is None:
            db.session.add(UserRole(user_id=user.id, role=role))
    except Exception:
        # Optional secondary table on minimal schemas
        pass


def sync_impersonation_pool(per_role: int = 3) -> dict[str, Any]:
    """Ensure exactly `per_role` active qa_pool_<role>_<1..N> accounts per role.

    - Strictly NEVER modifies or touches real users.
    - Restores previously deactivated/banned qa_pool_* accounts.
    - Creates Student records for `student` and confirmed FamilyTie for `parent`.
    """
    try:
        from app.qa.sandbox_mode import is_sandbox_mode
        if is_sandbox_mode():
            from app.qa.sandbox_scenarios import seed_sandbox_baseline
            seed_res = seed_sandbox_baseline()
            groups = list_impersonation_pool_grouped(per_role=per_role)
            total = sum(len(g.get("items") or []) for g in groups)
            return {
                "per_role": per_role,
                "roles_count": len(groups),
                "total_active": total,
                "created": seed_res.get("count", 0),
                "restored": 0,
                "updated": 0,
                "sandbox": True,
            }
    except Exception as exc:
        logger.warning("Sandbox sync_impersonation_pool fallback: %s", exc)

    per_role = max(1, min(int(per_role or 3), 5))
    created = 0
    restored = 0
    updated = 0
    per_role_counts: dict[str, int] = {}
    pool_students: list[User] = []

    for meta in POOL_ROLES:
        role = meta["role"]
        label = meta["label"]
        role_active = 0
        for idx in range(1, per_role + 1):
            username = f"qa_pool_{role}_{idx}"
            display_name = f"Тест: {label} #{idx}"
            email = f"{username}@pool.boostudy.local"

            user = User.query.filter_by(username=username).first()
            if user is None:
                user = User(
                    username=username,
                    email=email,
                    password_hash=generate_password_hash(secrets.token_urlsafe(32)),
                    role=role,
                    is_active=True,
                    is_qa_pool=True,
                )
                if hasattr(user, "full_name"):
                    user.full_name = display_name
                if hasattr(user, "custom_status"):
                    user.custom_status = ""
                if hasattr(user, "is_demo_user"):
                    user.is_demo_user = False
                db.session.add(user)
                db.session.flush()
                created += 1
            else:
                changed = False
                if not user.is_active:
                    user.is_active = True
                    restored += 1
                    changed = True
                if not getattr(user, "is_qa_pool", False):
                    user.is_qa_pool = True
                    changed = True
                if (user.role or "").lower() != role:
                    user.role = role
                    changed = True
                if hasattr(user, "full_name") and user.full_name != display_name:
                    user.full_name = display_name
                    changed = True
                if hasattr(user, "custom_status") and user.custom_status == "__pending_approval__":
                    user.custom_status = ""
                    changed = True
                if changed:
                    updated += 1

            _ensure_user_role_row(user, role)
            if role == "student":
                _ensure_student_profile(user, display_name)
                pool_students.append(user)
            elif role == "parent":
                target_student = pool_students[(idx - 1) % len(pool_students)] if pool_students else None
                _ensure_parent_link(user, target_student)
            role_active += 1
        per_role_counts[role] = role_active

    db.session.commit()
    return {
        "per_role": per_role,
        "roles_count": len(POOL_ROLES),
        "total_active": sum(per_role_counts.values()),
        "created": created,
        "restored": restored,
        "updated": updated,
        "counts": per_role_counts,
    }


def list_impersonation_pool_grouped(per_role: int = 3) -> list[dict[str, Any]]:
    """Return active qa_pool_<role>_<1..N> accounts grouped by role for Alt+I modal.

    In SANDBOX_MODE, returns all sandbox role profiles (sb_*, qa_pool_*, pending)
    so the Alt+I modal is never empty inside the isolated sandbox.
    """
    try:
        from app.qa.sandbox_mode import is_sandbox_mode
        if is_sandbox_mode():
            from app.qa.sandbox_scenarios import seed_sandbox_baseline
            seed_sandbox_baseline()
            sb_users = (
                User.query.filter(
                    User.username.like("sb_%") | User.username.like("qa_pool_%")
                )
                .order_by(User.id.asc())
                .limit(60)
                .all()
            )
            if not sb_users:
                seed_sandbox_baseline()
                sb_users = User.query.filter(User.username.like("sb_%")).order_by(User.id.asc()).all()

            by_id = {u.id: u for u in sb_users}
            all_students = Student.query.all()
            student_by_user_id = {s.user_id: s for s in all_students if s.user_id}
            # Load Enrollments & FamilyTies for rich card metadata
            teacher_names_by_student_uid: dict[int, list[str]] = {}
            student_names_by_teacher_uid: dict[int, list[str]] = {}
            try:
                from core.db_models import Enrollment
                for en in Enrollment.query.filter_by(status="active").all():
                    t_u = by_id.get(en.tutor_id)
                    s_u = by_id.get(en.student_id)
                    if t_u and s_u and t_u.username != "creator":
                        t_name = (getattr(t_u, "full_name", None) or t_u.username).split("·")[0].strip()
                        s_name = (getattr(s_u, "full_name", None) or s_u.username).split()[0]
                        teacher_names_by_student_uid.setdefault(s_u.id, []).append(t_name)
                        student_names_by_teacher_uid.setdefault(t_u.id, []).append(s_name)
            except Exception:
                pass

            parent_names_by_student_uid: dict[int, list[str]] = {}
            child_names_by_parent_uid: dict[int, list[str]] = {}
            try:
                for ft in FamilyTie.query.filter_by(is_confirmed=True).all():
                    p_u = by_id.get(ft.parent_id)
                    s_u = by_id.get(ft.student_id)
                    if p_u and s_u:
                        p_name = (getattr(p_u, "full_name", None) or p_u.username).split("(")[0].strip()
                        s_name = (getattr(s_u, "full_name", None) or s_u.username).strip()
                        parent_names_by_student_uid.setdefault(s_u.id, []).append(p_name)
                        child_names_by_parent_uid.setdefault(p_u.id, []).append(s_name)
            except Exception:
                pass

            buckets: dict[str, list[dict[str, Any]]] = {
                "admin": [], "tutor": [], "student": [], "parent": [], "pending": []
            }
            for u in sb_users:
                uname = str(getattr(u, "username", "") or "")
                role = str(getattr(u, "role", "") or "").lower()
                if role == "creator" or uname == "creator":
                    continue
                if uname.startswith("sb_gen_"):
                    continue
                meta_tags: list[str] = []
                if not u.is_active or "pending" in uname:
                    meta_tags.append("Ожидает одобрения")
                    bkey = "pending"
                elif role in {"admin", "chief_admin"}:
                    meta_tags.append("Полный доступ")
                    bkey = "admin"
                elif role in {"tutor", "teacher"}:
                    kids = student_names_by_teacher_uid.get(u.id, [])
                    meta_tags.append(f"Ученики: {', '.join(kids)}" if kids else "Без учеников")
                    bkey = "tutor"
                elif role == "parent":
                    kids = child_names_by_parent_uid.get(u.id, [])
                    meta_tags.append(f"Ученик: {', '.join(kids)}" if kids else "Без привязки")
                    bkey = "parent"
                else:
                    st = student_by_user_id.get(u.id)
                    t_list = teacher_names_by_student_uid.get(u.id, [])
                    p_list = parent_names_by_student_uid.get(u.id, [])
                    if t_list:
                        meta_tags.append(f"Препод: {t_list[0]}")
                    if p_list:
                        meta_tags.append(f"Родитель: {p_list[0]}")
                    if st is not None:
                        meta_tags.append(f"{int(st.lessons_balance or 0)} ур.")
                    bkey = "student"

                buckets[bkey].append({
                    "id": u.id,
                    "username": uname,
                    "role": role,
                    "display_name": getattr(u, "full_name", None) or uname,
                    "is_active": bool(u.is_active),
                    "meta_tags": meta_tags,
                })

            meta_list = [
                ("admin", "Администраторы", "ph-shield-star", "rose"),
                ("tutor", "Преподаватели", "ph-chalkboard-teacher", "indigo"),
                ("student", "Ученики", "ph-student", "blue"),
                ("parent", "Родители", "ph-users-three", "amber"),
                ("pending", "На модерации", "ph-clock", "slate"),
            ]
            return [
                {"role": k, "label": lbl, "icon": ico, "accent": acc, "items": buckets[k][:3] if len(buckets[k]) > 3 and k != "pending" else buckets[k]}
                for k, lbl, ico, acc in meta_list
                if buckets[k]
            ]
    except Exception as exc:
        logger.warning("Sandbox list_impersonation_pool_grouped fallback: %s", exc)

    expected_usernames = [
        f"qa_pool_{meta['role']}_{idx}"
        for meta in POOL_ROLES
        for idx in range(1, max(1, int(per_role or 3)) + 1)
    ]
    users = (
        User.query.filter(
            User.username.in_(expected_usernames),
            User.is_qa_pool.is_(True),
            User.is_active.is_(True),
        )
        .all()
    )
    by_username = {u.username: u for u in users}

    groups: list[dict[str, Any]] = []
    for meta in POOL_ROLES:
        role = meta["role"]
        items = []
        for idx in range(1, max(1, int(per_role or 3)) + 1):
            uname = f"qa_pool_{role}_{idx}"
            u = by_username.get(uname)
            if not u:
                continue
            items.append({
                "id": u.id,
                "username": u.username,
                "role": u.role,
                "display_name": getattr(u, "full_name", None) or f"Тест: {meta['label']} #{idx}",
                "is_active": bool(u.is_active),
            })
        groups.append({
            "role": role,
            "label": meta["label"],
            "icon": meta["icon"],
            "accent": meta["accent"],
            "items": items,
        })
    return groups
