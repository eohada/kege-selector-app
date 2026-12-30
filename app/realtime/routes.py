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
from app.realtime.events import build_safe_lesson_payload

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
