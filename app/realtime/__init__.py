"""BooStudy Live — единая расширяемая шина событий реального времени."""
from app.realtime.auth import (
    get_live_env,
    mint_live_token,
    verify_live_token,
)
from app.realtime.events import (
    build_safe_assignment_payload,
    build_safe_lesson_payload,
    build_safe_submission_payload,
    emit_assignment_event,
    emit_submission_comment_event,
    emit_submission_event,
    enqueue_live_event,
    publish_live_event,
    register_local_dispatcher,
    register_session_hooks,
    targets_for_assignment,
    targets_for_lesson,
    targets_for_student,
    targets_for_submission,
)
from app.realtime.live_namespace import register_live_namespace
from app.realtime.routes import live_bp

__all__ = [
    "build_safe_assignment_payload",
    "build_safe_lesson_payload",
    "build_safe_submission_payload",
    "emit_assignment_event",
    "emit_submission_comment_event",
    "emit_submission_event",
    "enqueue_live_event",
    "get_live_env",
    "live_bp",
    "mint_live_token",
    "publish_live_event",
    "register_live_namespace",
    "register_local_dispatcher",
    "register_session_hooks",
    "targets_for_assignment",
    "targets_for_lesson",
    "targets_for_student",
    "targets_for_submission",
    "verify_live_token",
]
