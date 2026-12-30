"""BooStudy Live — единая расширяемая шина событий реального времени."""
from app.realtime.auth import (
    get_live_env,
    mint_live_token,
    verify_live_token,
)
from app.realtime.events import (
    build_safe_lesson_payload,
    enqueue_live_event,
    publish_live_event,
    register_local_dispatcher,
    register_session_hooks,
    targets_for_lesson,
    targets_for_student,
)
from app.realtime.live_namespace import register_live_namespace
from app.realtime.routes import live_bp

__all__ = [
    "build_safe_lesson_payload",
    "enqueue_live_event",
    "get_live_env",
    "live_bp",
    "mint_live_token",
    "publish_live_event",
    "register_live_namespace",
    "register_local_dispatcher",
    "register_session_hooks",
    "targets_for_lesson",
    "targets_for_student",
    "verify_live_token",
]
