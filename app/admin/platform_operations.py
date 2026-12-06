"""Read a bounded, sanitized host-status snapshot without host privileges."""
from __future__ import annotations

import json
import os
import re
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


MAX_SNAPSHOT_BYTES = 16 * 1024
MAX_SNAPSHOT_AGE = timedelta(minutes=10)
MAX_CLOCK_SKEW = timedelta(seconds=60)
_STATUSES = {"ok", "degraded", "unavailable", "unknown"}
_SLOTS = {"blue", "green"}
_REVISION_RE = re.compile(r"^[0-9a-f]{7,40}$")
_OFFSET_RE = re.compile(r"(?:Z|[+-]\d{2}:\d{2})$", re.IGNORECASE)


def _unavailable(reason: str, generated_at_utc: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"available": False, "reason": reason}
    if generated_at_utc:
        result["generated_at_utc"] = generated_at_utc
    return result


def _parse_aware_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not _OFFSET_RE.search(value.strip()):
        return None
    try:
        from app.utils.timezone import to_utc_instant

        return to_utc_instant(value, assume_utc_if_naive=False)
    except (TypeError, ValueError, OverflowError):
        return None


def _is_nonnegative_integer(value: Any) -> bool:
    return type(value) is int and 0 <= value <= 10**15


def _is_revision(value: Any) -> bool:
    return value is None or (isinstance(value, str) and _REVISION_RE.fullmatch(value) is not None)


def _has_exact_keys(value: Any, keys: set[str]) -> bool:
    return isinstance(value, dict) and set(value) == keys


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _validated_snapshot(payload: Any, now: datetime) -> tuple[dict[str, Any], datetime] | None:
    if not _has_exact_keys(payload, {"schema_version", "generated_at_utc", "application", "services", "host", "backups"}):
        return None
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1:
        return None

    generated_at = _parse_aware_utc(payload["generated_at_utc"])
    if generated_at is None:
        return None

    application = payload["application"]
    if not _has_exact_keys(application, {"readiness", "active_slot", "active_revision", "standby_slot", "standby_revision"}):
        return None
    if not isinstance(application["readiness"], str) or application["readiness"] not in _STATUSES:
        return None
    for key in ("active_slot", "standby_slot"):
        if application[key] is not None and (
            not isinstance(application[key], str) or application[key] not in _SLOTS
        ):
            return None
    if not _is_revision(application["active_revision"]) or not _is_revision(application["standby_revision"]):
        return None

    services = payload["services"]
    service_names = {"postgres", "redis", "celery_worker", "celery_beat", "python_worker", "livekit"}
    if not _has_exact_keys(services, service_names) or any(
        not isinstance(value, str) or value not in _STATUSES for value in services.values()
    ):
        return None

    host = payload["host"]
    host_keys = {"disk_free_bytes", "memory_available_bytes", "server_errors_5m"}
    if not _has_exact_keys(host, host_keys) or any(not _is_nonnegative_integer(value) for value in host.values()):
        return None

    backups = payload["backups"]
    backup_keys = {"last_success_at_utc", "last_snapshot_at_utc"}
    if not _has_exact_keys(backups, backup_keys):
        return None
    normalized_backups: dict[str, str | None] = {}
    for key, value in backups.items():
        if value is None:
            normalized_backups[key] = None
            continue
        parsed = _parse_aware_utc(value)
        if parsed is None or parsed > now + MAX_CLOCK_SKEW:
            return None
        from app.utils.timezone import format_utc_iso_z

        normalized_backups[key] = format_utc_iso_z(parsed)

    normalized = {
        "application": {
            "readiness": application["readiness"],
            "active_slot": application["active_slot"],
            "active_revision": application["active_revision"],
            "standby_slot": application["standby_slot"],
            "standby_revision": application["standby_revision"],
        },
        "services": dict(services),
        "host": dict(host),
        "backups": normalized_backups,
    }
    return normalized, generated_at


def read_host_status_snapshot(snapshot_path: str | os.PathLike[str] | None, *, now: datetime | None = None) -> dict[str, Any]:
    """Return a validated snapshot or a reason-coded unavailable result.

    ``snapshot_path`` must come from trusted server configuration, never request
    data. Callers should mount the producer's one JSON file read-only.
    """
    if not snapshot_path:
        return _unavailable("not_configured")

    path = Path(snapshot_path)
    descriptor: int | None = None
    try:
        if path.is_symlink() or path.parent.is_symlink():
            return _unavailable("invalid_snapshot")
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o137:
            return _unavailable("invalid_snapshot")
        if metadata.st_size > MAX_SNAPSHOT_BYTES:
            return _unavailable("invalid_snapshot")
        with os.fdopen(descriptor, "rb") as snapshot_file:
            descriptor = None
            raw = snapshot_file.read(MAX_SNAPSHOT_BYTES + 1)
    except FileNotFoundError:
        return _unavailable("not_configured")
    except OSError:
        return _unavailable("unavailable")
    finally:
        if descriptor is not None:
            os.close(descriptor)

    if len(raw) > MAX_SNAPSHOT_BYTES:
        return _unavailable("invalid_snapshot")
    try:
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return _unavailable("invalid_snapshot")

    if now is None:
        from app.utils.timezone import utc_now

        now = utc_now()
    if now.tzinfo is None:
        return _unavailable("invalid_snapshot")
    now_utc = now.astimezone(timezone.utc)
    validated = _validated_snapshot(payload, now_utc)
    if validated is None:
        return _unavailable("invalid_snapshot")

    data, generated_at = validated
    from app.utils.timezone import format_utc_iso_z

    generated_at_utc = format_utc_iso_z(generated_at)
    age = now_utc - generated_at
    if age < -MAX_CLOCK_SKEW:
        return _unavailable("invalid_snapshot", generated_at_utc)
    if age > MAX_SNAPSHOT_AGE:
        return _unavailable("stale", generated_at_utc)

    return {
        "available": True,
        "generated_at_utc": generated_at_utc,
        "age_seconds": max(0, int(age.total_seconds())),
        "data": data,
    }
