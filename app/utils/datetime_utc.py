"""UTC helpers, user-facing timezone name, and JSON-safe ISO-8601 (Z).

Delegates to canonical app.utils.timezone implementation while maintaining
full backward compatibility for existing callers.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.utils.timezone import (
    UTC,
    LEGACY_TIMEZONE as MOSCOW_TZ,
    canonical_timezone_name,
    format_utc_iso_z as as_utc_iso_z,
    get_timezone,
    is_valid_timezone,
    parse_local_to_utc,
    to_utc_instant,
    utc_now,
)


def coerce_to_utc(dt: datetime | None) -> datetime | None:
    """Normalize datetime to aware UTC datetime."""
    return to_utc_instant(dt, assume_utc_if_naive=True)


def effective_timezone_name(user) -> str:
    """Return the canonical persisted IANA zone for a user, with Moscow fallback."""
    if not user:
        return 'Europe/Moscow'

    # Users.timezone_iana is canonical. UserProfile.timezone remains a legacy mirror.
    iana = (getattr(user, 'timezone_iana', None) or '').strip()
    if iana:
        try:
            return ZoneInfo(canonical_timezone_name(iana)).key
        except Exception:
            pass

    # 2. Profile timezone
    prof = getattr(user, 'profile', None)
    if prof and getattr(prof, 'timezone', None):
        prof_tz = str(prof.timezone).strip()
        if prof_tz:
            try:
                return ZoneInfo(canonical_timezone_name(prof_tz)).key
            except Exception:
                pass

    return 'Europe/Moscow'


def set_user_timezone(user, timezone_name: str, mode: str = 'manual') -> str:
    """Persist the selected IANA zone and keep the legacy profile mirror aligned."""
    selected_mode = str(mode or 'manual').strip().lower()
    if selected_mode not in {'auto', 'manual'}:
        raise ValueError("timezone mode must be 'auto' or 'manual'")
    if not is_valid_timezone(timezone_name):
        raise ValueError('timezone must be a valid IANA timezone')
    selected_zone = canonical_timezone_name(timezone_name)
    user.timezone_mode = selected_mode
    user.timezone_iana = selected_zone
    profile = getattr(user, 'profile', None)
    if profile is not None:
        profile.timezone = selected_zone
    return selected_zone


def deadline_from_form_to_utc(dt: datetime, timezone_name: str | None = None, fold: int | None = None) -> datetime:
    """Convert datetime-local input in the user's IANA zone to one UTC instant."""
    if dt.tzinfo is not None and dt.utcoffset() is not None:
        return dt.astimezone(UTC)
    zone_name = canonical_timezone_name(timezone_name or MOSCOW_TZ.key)
    return parse_local_to_utc(
        dt.date().isoformat(),
        dt.time().isoformat(timespec='minutes'),
        zone_name,
        fold=fold,
        ambiguous_policy='reject',
    )
