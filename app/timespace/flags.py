import os

from flask import current_app


def _prod_blocked() -> bool:
    """Fail-closed in production unless explicit double opt-in is configured."""
    environment = (current_app.config.get("ENVIRONMENT") or os.getenv("ENVIRONMENT", "")).lower()
    if environment not in {"production", "prod"}:
        return False
    opt_in = bool(current_app.config.get("TIMESPACE_PROD_OPT_IN", False)) or os.getenv("BOOSTUDY_TIMESPACE_PROD_OPT_IN") == "1"
    return not opt_in


def personal_domain_enabled() -> bool:
    if _prod_blocked():
        return False
    return bool(current_app.config.get("TIMESPACE_PERSONAL_ENABLED", False)) or os.getenv("BOOSTUDY_TIMESPACE_PERSONAL_ENABLED") == "1"


def student_workspace_v4_enabled() -> bool:
    """Keep the new student composition opt-in until it passes local acceptance."""
    if _prod_blocked():
        return False
    if not personal_domain_enabled():
        return False
    return bool(current_app.config.get("TIMESPACE_STUDENT_V4_ENABLED", False)) or os.getenv("BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED") == "1"


def teacher_workspace_v5_enabled() -> bool:
    """Enable Teacher TimeSpace Pro (Phase V)."""
    if _prod_blocked():
        return False
    if not personal_domain_enabled():
        return False
    return bool(current_app.config.get("TIMESPACE_TEACHER_V5_ENABLED", False)) or os.getenv("BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED") == "1"


def reminders_enabled() -> bool:
    if _prod_blocked():
        return False
    if not personal_domain_enabled():
        return False
    return bool(current_app.config.get("TIMESPACE_REMINDERS_ENABLED", False)) or os.getenv("BOOSTUDY_TIMESPACE_REMINDERS_ENABLED") == "1"
