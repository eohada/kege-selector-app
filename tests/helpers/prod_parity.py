"""Load prod feature flags for local tests and Playwright visual verification."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
MANIFEST_PATH = ROOT / "config" / "prod_feature_flags.json"

SECRET_KEY_RE = re.compile(
    r"(SECRET|KEY|TOKEN|PASS|DATABASE|REDIS|SMTP|S3|DSN|CREDENTIAL|WEBHOOK|AUTH|PRIVATE|RELAY|TELEGRAM|DAILY|COOKIE|EMAIL|URL|HOST|PORT|ADDR|BOT)",
    re.I,
)

# Canonical prod template map verified against prod_feature_flags.json
EXPECTED_PROD_TEMPLATES: dict[str, str] = {
    "student:/dashboard": "sandbox/student_dashboard.html",
    "tutor:/dashboard": "sandbox/dashboard_teacher.html",
    "parent:/parents/dashboard": "sandbox/parents_dashboard.html",
    "student:/schedule": "sandbox/student_timespace_v4.html",
    "tutor:/schedule": "sandbox/teacher_timespace_v5.html",
    "tutor:/students": "sandbox/students.html",
    "tutor:/assignments": "assignments_list.html",
    "student:/theory": "sandbox/theory_experience.html",
    "tutor:/library": "main/library.html",
    "student:/workspace/profile": "sandbox/profile.html",
    "creator:/workspace/profile": "sandbox/profile.html",
    "creator:/admin/users": "sandbox/admin/users.html",
    "creator:/admin/testers": "sandbox/admin/qa_dashboard.html",
    "creator:/admin/telegram-links": "sandbox/admin/telegram_links.html",
}

# Legacy fallback templates that MUST NEVER render under prod parity flags
FORBIDDEN_LEGACY_TEMPLATES: set[str] = {
    "sandbox/student_schedule.html",
    "sandbox/teacher_schedule_temporal_canvas.html",
    "sandbox/teacher_schedule.html",
}

_CONFIG_MAP: dict[str, str] = {
    "BOOSTUDY_TIMESPACE_PERSONAL_ENABLED": "TIMESPACE_PERSONAL_ENABLED",
    "BOOSTUDY_TIMESPACE_PROD_OPT_IN": "TIMESPACE_PROD_OPT_IN",
    "BOOSTUDY_TIMESPACE_REMINDERS_ENABLED": "TIMESPACE_REMINDERS_ENABLED",
    "BOOSTUDY_TIMESPACE_STUDENT_V4_ENABLED": "TIMESPACE_STUDENT_V4_ENABLED",
    "BOOSTUDY_TIMESPACE_TEACHER_V5_ENABLED": "TIMESPACE_TEACHER_V5_ENABLED",
    "ORISTERA_NEXT_SWITCH_ENABLED": "ORISTERA_NEXT_SWITCH_ENABLED",
}


def load_prod_feature_flags(path: Path | None = None) -> dict[str, str]:
    """Read and validate sanitized prod UI/feature flags."""
    target = path or MANIFEST_PATH
    raw = json.loads(target.read_text(encoding="utf-8"))
    flags = raw.get("flags") or {}
    if not isinstance(flags, dict):
        raise ValueError("config/prod_feature_flags.json: 'flags' must be an object")
    violations = [k for k in flags if SECRET_KEY_RE.search(k)]
    if violations:
        raise ValueError(f"Secret-like keys forbidden in prod_feature_flags.json: {violations}")
    return {str(k): str(v) for k, v in flags.items()}


def apply_prod_feature_flags_env(monkeypatch: Any | None = None) -> dict[str, str]:
    """Apply sanitized prod UI/feature flags to os.environ (safe for local SQLite/Redis)."""
    flags = load_prod_feature_flags()
    for k, v in flags.items():
        if monkeypatch is not None:
            monkeypatch.setenv(k, v)
        else:
            os.environ[k] = v
    return flags


def apply_prod_feature_flags_app(app: Any, flags: dict[str, str] | None = None) -> dict[str, str]:
    """Mirror sanitized prod UI/feature flags into Flask app.config."""
    active = flags if flags is not None else load_prod_feature_flags()
    for env_key, cfg_key in _CONFIG_MAP.items():
        if env_key in active:
            app.config[cfg_key] = str(active[env_key]).strip().lower() in ("1", "true", "yes", "on")
    return active


def assert_template_parity(route_key: str, actual_template: str) -> None:
    """Fail loudly if a route falls back to a legacy template or drifts from prod."""
    if actual_template in FORBIDDEN_LEGACY_TEMPLATES:
        raise AssertionError(
            f"Legacy fallback template rendered for {route_key}: {actual_template}. "
            f"Did you load config/prod_feature_flags.json via tests/helpers/prod_parity.py?"
        )
    expected = EXPECTED_PROD_TEMPLATES.get(route_key)
    if expected and actual_template != expected:
        raise AssertionError(
            f"Template parity mismatch for {route_key}: got {actual_template}, expected {expected}"
        )
