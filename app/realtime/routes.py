"""HTTP-ручки BooStudy Live: выдача токена, статус протокола и точечный GET урока."""
from __future__ import annotations

from flask import Blueprint, jsonify, make_response, session
from flask_login import current_user, login_required

from app.realtime.auth import (
    DEFAULT_TOKEN_TTL_SECONDS,
    PROTOCOL_VERSION,
    get_live_env,
    mint_live_token,
)
from app.realtime.events import (
    build_safe_assignment_payload,
    build_safe_lesson_payload,
    build_safe_submission_payload,
)

live_bp = Blueprint("live", __name__)


def _can_view_lesson_payload(user, lesson) -> tuple[bool, str]:
    """Возвращает (allowed, audience) для безопасного GET /api/schedule/lesson/<id>."""
    if not user or not getattr(user, "is_authenticated", False) or lesson is None:
        return False, "student"
    role = str(getattr(user, "role", "") or "").strip().lower()
    uid = int(user.id)

    if role in ("creator", "admin", "chief_admin") or (
        hasattr(user, "is_creator") and user.is_creator()
    ) or (hasattr(user, "is_admin") and user.is_admin()):
        return True, "teacher"

    if lesson.teacher_id and int(lesson.teacher_id) == uid:
        return True, "teacher"

    student = getattr(lesson, "student", None)
    if student is not None:
        if getattr(student, "mentor_id", None) and int(student.mentor_id) == uid:
            return True, "teacher"
        if getattr(student, "user_id", None) and int(student.user_id) == uid:
            return True, "student"
        if role == "parent" and getattr(student, "user_id", None):
            from core.db_models import FamilyTie

            tie = FamilyTie.query.filter_by(
                parent_id=uid,
                student_id=int(student.user_id),
                is_confirmed=True,
            ).first()
            if tie is not None:
                return True, "parent"

    return False, "student"


@live_bp.route("/api/live/status", methods=["GET"])
def live_status():
    resp = make_response(
        jsonify({"ok": True, "protocol": PROTOCOL_VERSION, "env": get_live_env()})
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@live_bp.route("/api/live/token", methods=["GET"])
@login_required
def live_token():
    env = get_live_env()
    token = mint_live_token(current_user, session_obj=session, env=env)
    impersonator_id = session.get("impersonator_id")
    resp = make_response(
        jsonify(
            {
                "ok": True,
                "protocol": PROTOCOL_VERSION,
                "env": env,
                "token": token,
                "user_id": int(current_user.id),
                "role": str(getattr(current_user, "role", "") or "").lower(),
                "is_impersonating": bool(impersonator_id),
                "impersonator_id": int(impersonator_id) if impersonator_id else None,
                "ttl_seconds": DEFAULT_TOKEN_TTL_SECONDS,
            }
        )
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@live_bp.route("/api/schedule/lesson/<int:lesson_id>", methods=["GET"])
@login_required
def live_get_lesson(lesson_id: int):
    """Точечная подгрузка одного урока без перезагрузки страницы (RBAC + без приватных заметок)."""
    from core.db_models import Lesson

    lesson = Lesson.query.get(lesson_id)
    if lesson is None:
        return jsonify({"ok": False, "error": "not_found"}), 404

    allowed, audience = _can_view_lesson_payload(current_user, lesson)
    if not allowed:
        return jsonify({"ok": False, "error": "forbidden"}), 403

    payload = build_safe_lesson_payload(lesson, audience=audience)
    resp = make_response(jsonify({"ok": True, "lesson": payload}))
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _is_privileged(user) -> bool:
    role = str(getattr(user, "role", "") or "").strip().lower()
    return (
        role in ("creator", "admin", "chief_admin")
        or bool(hasattr(user, "is_creator") and user.is_creator())
        or bool(hasattr(user, "is_admin") and user.is_admin())
    )


def _is_confirmed_parent_of(parent_user_id: int, student_user_id: int | None) -> bool:
    if not student_user_id:
        return False
    from core.db_models import FamilyTie

    tie = FamilyTie.query.filter_by(
        parent_id=int(parent_user_id),
        student_id=int(student_user_id),
        is_confirmed=True,
    ).first()
    return tie is not None


def _can_view_assignment_payload(user, assignment) -> tuple[bool, str, object | None]:
    """Возвращает (allowed, audience, own_submission_or_none)."""
    if not user or not getattr(user, "is_authenticated", False) or assignment is None:
        return False, "student", None
    uid = int(user.id)
    if _is_privileged(user):
        return True, "teacher", None
    if assignment.created_by_id and int(assignment.created_by_id) == uid:
        return True, "teacher", None

    from core.db_models import Student, Submission

    role = str(getattr(user, "role", "") or "").strip().lower()
    subs = Submission.query.filter_by(assignment_id=int(assignment.assignment_id)).all()
    for sub in subs:
        st = getattr(sub, "student", None) or (Student.query.get(sub.student_id) if sub.student_id else None)
        if st is None:
            continue
        if getattr(st, "mentor_id", None) and int(st.mentor_id) == uid:
            return True, "teacher", sub
        if getattr(st, "user_id", None) and int(st.user_id) == uid:
            return True, "student", sub
        if role == "parent" and _is_confirmed_parent_of(uid, getattr(st, "user_id", None)):
            return True, "parent", sub

    return False, "student", None


def _can_view_submission_payload(user, submission) -> tuple[bool, str]:
    if not user or not getattr(user, "is_authenticated", False) or submission is None:
        return False, "student"
    uid = int(user.id)
    if _is_privileged(user):
        return True, "teacher"
    asgn = getattr(submission, "assignment", None)
    if asgn is not None and asgn.created_by_id and int(asgn.created_by_id) == uid:
        return True, "teacher"
    st = getattr(submission, "student", None)
    if st is not None:
        if getattr(st, "mentor_id", None) and int(st.mentor_id) == uid:
            return True, "teacher"
        if getattr(st, "user_id", None) and int(st.user_id) == uid:
            return True, "student"
        role = str(getattr(user, "role", "") or "").strip().lower()
        if role == "parent" and _is_confirmed_parent_of(uid, getattr(st, "user_id", None)):
            return True, "parent"
    return False, "student"


@live_bp.route("/api/live/assignment/<int:assignment_id>", methods=["GET"])
@login_required
def live_get_assignment(assignment_id: int):
    """Точечный безопасный GET работы с RBAC (без условий/ответов/черновиков)."""
    from core.db_models import Assignment

    asgn = Assignment.query.get(assignment_id)
    if asgn is None:
        return jsonify({"ok": False, "error": "not_found"}), 404

    allowed, audience, own_sub = _can_view_assignment_payload(current_user, asgn)
    if not allowed:
        return jsonify({"ok": False, "error": "forbidden"}), 403

    payload = build_safe_assignment_payload(asgn, audience=audience, submission=own_sub)
    resp = make_response(jsonify({"ok": True, "assignment": payload}))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@live_bp.route("/api/live/submission/<int:submission_id>", methods=["GET"])
@login_required
def live_get_submission(submission_id: int):
    """Точечный безопасный GET сдачи с RBAC (без черновых оценок и приватных заметок)."""
    from core.db_models import Submission

    sub = Submission.query.get(submission_id)
    if sub is None:
        return jsonify({"ok": False, "error": "not_found"}), 404

    allowed, audience = _can_view_submission_payload(current_user, sub)
    if not allowed:
        return jsonify({"ok": False, "error": "forbidden"}), 403

    payload = build_safe_submission_payload(sub, audience=audience)
    resp = make_response(jsonify({"ok": True, "submission": payload}))
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _lesson_summary_card(lesson, user) -> dict | None:
    if lesson is None:
        return None
    from app.utils.datetime_utc import effective_timezone_name
    from app.utils.timezone import format_viewer_dt

    try:
        tz_name = effective_timezone_name(user)
        date_label = format_viewer_dt(lesson.lesson_date, tz_name, "%d.%m в %H:%M") if lesson.lesson_date else ""
    except Exception:
        date_label = lesson.lesson_date.strftime("%d.%m в %H:%M") if lesson.lesson_date else ""
    return {
        "lesson_id": int(lesson.lesson_id),
        "topic": (lesson.topic or "Занятие без темы").strip(),
        "status": str(lesson.status or "planned"),
        "duration": int(lesson.duration or 60),
        "lesson_format": lesson.lesson_format or "",
        "date_label": date_label,
        "room_url": f"/lesson/{int(lesson.lesson_id)}/classroom",
    }


@live_bp.route("/api/live/dashboard-summary", methods=["GET"])
@login_required
def live_dashboard_summary():
    """Лёгкий RBAC-срез для живого обновления дашбордов (урок сейчас, hero CTA, счётчики работ)."""
    from datetime import timedelta

    from app.utils.timezone import utc_now
    from core.db_models import Assignment, Lesson, Student, Submission

    role = str(getattr(current_user, "role", "") or "").strip().lower()
    uid = int(current_user.id)
    now = utc_now()

    if role == "student":
        from app.realtime.dashboard_state import serialize_student_dashboard_live_state

        student = Student.query.filter_by(user_id=uid).first()
        payload = serialize_student_dashboard_live_state(student, current_user)
        resp = make_response(jsonify(payload))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    if role == "parent":
        from core.db_models import FamilyTie

        ties = FamilyTie.query.filter_by(parent_id=uid, is_confirmed=True).all()
        child_user_ids = [int(t.student_id) for t in ties if t.student_id]
        children_data = []
        if child_user_ids:
            students = Student.query.filter(Student.user_id.in_(child_user_ids)).all()
            for st in students:
                latest_sub = (
                    Submission.query.filter_by(student_id=st.student_id)
                    .filter(Submission.status.in_(["GRADED", "RETURNED", "SUBMITTED"]))
                    .order_by(Submission.graded_at.desc().nullslast(), Submission.submission_id.desc())
                    .first()
                )
                children_data.append(
                    {
                        "student_id": int(st.student_id),
                        "name": st.name or "",
                        "latest_submission": build_safe_submission_payload(latest_sub, audience="parent") if latest_sub else None,
                    }
                )
        resp = make_response(jsonify({"ok": True, "role": "parent", "children": children_data}))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    # Teacher / tutor / admin / creator
    q_subs = Submission.query.filter(Submission.status == "SUBMITTED")
    q_asgns = Assignment.query.filter(Assignment.is_active.is_(True))
    if not _is_privileged(current_user):
        q_asgns = q_asgns.filter(Assignment.created_by_id == uid)
        q_subs = q_subs.join(Assignment, Assignment.assignment_id == Submission.assignment_id).filter(
            Assignment.created_by_id == uid
        )
    resp = make_response(
        jsonify(
            {
                "ok": True,
                "role": role,
                "review_queue_count": int(q_subs.count()),
                "active_assignments_count": int(q_asgns.count()),
            }
        )
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---------------------------------------------------------------------------
# Stage 3 (v3.39.0): Lightweight RBAC GET endpoints for Live sync
# ---------------------------------------------------------------------------

@live_bp.route("/api/live/files/<int:material_id>", methods=["GET"])
@login_required
def live_get_file(material_id: int):
    """Безопасный GET карточки файла LibraryMaterial с RBAC (приватные файлы -> 403)."""
    from core.db_models import LibraryMaterial

    mat = LibraryMaterial.query.get(material_id)
    if mat is None:
        return jsonify({"ok": False, "error": "not_found"}), 404

    uid = int(current_user.id)
    role = str(getattr(current_user, "role", "") or "").strip().lower()
    is_owner = bool(mat.teacher_id and int(mat.teacher_id) == uid)
    is_staff = _is_privileged(current_user) or is_owner
    if not is_staff:
        if not mat.is_visible_to_students:
            return jsonify({"ok": False, "error": "forbidden"}), 403
        # Проверяем, что ученик/родитель действительно относится к преподавателю-владельцу
        from app.realtime.events import _resolve_teacher_student_user_ids

        allowed_uids = _resolve_teacher_student_user_ids(mat.teacher_id)
        if role == "student":
            if uid not in allowed_uids:
                return jsonify({"ok": False, "error": "forbidden"}), 403
        elif role == "parent":
            from core.db_models import FamilyTie

            child_uids = {
                int(t.student_id)
                for t in FamilyTie.query.filter_by(parent_id=uid, is_confirmed=True).all()
                if t.student_id
            }
            if not (child_uids & allowed_uids):
                return jsonify({"ok": False, "error": "forbidden"}), 403
        else:
            return jsonify({"ok": False, "error": "forbidden"}), 403

    resp = make_response(jsonify({"ok": True, "material": mat.to_dict()}))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@live_bp.route("/api/live/theory-courses", methods=["GET"])
@login_required
def live_get_theory_courses():
    """Список доступных пользователю курсов теории с RBAC (закрытые курсы не утекают)."""
    from core.db_models import Course, Student, StudentCourseEnrollment

    uid = int(current_user.id)
    role = str(getattr(current_user, "role", "") or "").strip().lower()
    if _is_privileged(current_user) or role in ("tutor", "teacher"):
        rows = Course.query.order_by(Course.id.asc()).all()
    else:
        st = Student.query.filter_by(user_id=uid).first()
        if st is None:
            rows = []
        else:
            enr_ids = [
                int(e.course_id)
                for e in StudentCourseEnrollment.query.filter_by(student_id=st.student_id, is_active=True).all()
            ]
            rows = (
                Course.query.filter(Course.id.in_(enr_ids), Course.is_active.is_(True))
                .order_by(Course.id.asc())
                .all()
                if enr_ids
                else []
            )
    resp = make_response(
        jsonify(
            {
                "ok": True,
                "courses": [
                    {"id": int(c.id), "title": c.title or "", "slug": c.slug or "", "is_active": bool(c.is_active)}
                    for c in rows
                ],
            }
        )
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@live_bp.route("/api/live/student/<int:student_id>", methods=["GET"])
@login_required
def live_get_student(student_id: int):
    """Безопасный срез профиля ученика для мягкого обновления карточки/строки (RBAC 403)."""
    from core.db_models import Student

    st = Student.query.get(student_id)
    if st is None:
        return jsonify({"ok": False, "error": "not_found"}), 404

    uid = int(current_user.id)
    role = str(getattr(current_user, "role", "") or "").strip().lower()
    allowed = (
        _is_privileged(current_user)
        or (getattr(st, "mentor_id", None) and int(st.mentor_id) == uid)
        or (getattr(st, "user_id", None) and int(st.user_id) == uid)
        or (role == "parent" and _is_confirmed_parent_of(uid, getattr(st, "user_id", None)))
    )
    if not allowed:
        return jsonify({"ok": False, "error": "forbidden"}), 403

    payload = {
        "student_id": int(st.student_id),
        "user_id": int(st.user_id) if getattr(st, "user_id", None) else None,
        "name": st.name or "",
        "is_active": bool(getattr(st, "is_active", True)),
        "lessons_balance": int(getattr(st, "lessons_balance", 0) or 0),
        "mentor_id": int(st.mentor_id) if getattr(st, "mentor_id", None) else None,
        "school_class": getattr(st, "school_class", None),
        "target_score": getattr(st, "target_score", None),
    }
    resp = make_response(jsonify({"ok": True, "student": payload}))
    resp.headers["Cache-Control"] = "no-store"
    return resp
