"""Bounded recurrence expansion for personal calendar series."""
from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.utils.timezone import UTC

MAX_OCCURRENCES = 500
MAX_CANDIDATE_DAYS = 20000


def occurrence_key(day: date, local_time: time | None) -> str:
    return f"{day.isoformat()}T{local_time.strftime('%H:%M:%S') if local_time else 'ALL_DAY'}"


def _resolve_wall(day: date, at: time, zone: ZoneInfo, fold: int = 0) -> datetime | None:
    wall = datetime.combine(day, at.replace(tzinfo=None))
    aware = wall.replace(tzinfo=zone, fold=fold if fold in (0, 1) else 0)
    instant = aware.astimezone(UTC)
    if instant.astimezone(zone).replace(tzinfo=None) != wall:
        return None
    return instant


def matches_occurrence(series, day: date) -> bool:
    rule = series.recurrence or {}
    frequency = rule.get("frequency", "weekly")
    interval = max(1, min(int(rule.get("interval", 1)), 366))
    delta = (day - series.starts_on).days
    if delta < 0:
        return False
    if frequency == "daily":
        return delta % interval == 0
    if frequency == "weekdays":
        return day.weekday() < 5 and (delta // 7) % interval == 0
    if frequency == "weekly":
        weekdays = rule.get("weekdays") or [series.starts_on.weekday()]
        if day.weekday() not in {int(value) for value in weekdays if str(value).isdigit() and 0 <= int(value) <= 6}:
            return False
        return (delta // 7) % interval == 0
    if frequency == "monthly":
        month_delta = (day.year - series.starts_on.year) * 12 + day.month - series.starts_on.month
        if month_delta < 0 or month_delta % interval:
            return False
        month_day = rule.get("month_day", series.starts_on.day)
        if month_day == "last":
            wanted = calendar.monthrange(day.year, day.month)[1]
        else:
            wanted = int(month_day)
            if wanted < 1 or wanted > 31:
                return False
        return day.day == wanted
    raise ValueError("Unsupported recurrence frequency")


def validate_recurrence(rule: dict, start_date: date) -> dict:
    if not isinstance(rule, dict):
        raise ValueError("recurrence must be an object")
    frequency = rule.get("frequency", "weekly")
    if frequency not in {"daily", "weekdays", "weekly", "monthly"}:
        raise ValueError("frequency must be daily, weekdays, weekly or monthly")
    interval = int(rule.get("interval", 1))
    if interval < 1 or interval > 366:
        raise ValueError("interval must be between 1 and 366")
    result = {"frequency": frequency, "interval": interval}
    if frequency == "weekly":
        days = rule.get("weekdays", [start_date.weekday()])
        if not isinstance(days, list) or not days or any(not isinstance(day, int) or day < 0 or day > 6 for day in days):
            raise ValueError("weekdays must contain one or more numbers from 0 to 6")
        result["weekdays"] = sorted(set(days))
    if frequency == "monthly":
        month_day = rule.get("month_day", start_date.day)
        if month_day != "last" and (not isinstance(month_day, int) or month_day < 1 or month_day > 31):
            raise ValueError("month_day must be 1..31 or 'last'")
        result["month_day"] = month_day
    until = rule.get("until")
    if until:
        result["until"] = date.fromisoformat(until).isoformat()
        if date.fromisoformat(until) < start_date:
            raise ValueError("until cannot be before series start")
    count = rule.get("count")
    if count is not None:
        count = int(count)
        if count < 1 or count > 10000:
            raise ValueError("count must be between 1 and 10000")
        result["count"] = count
    return result


def expand_series(
    series,
    start_date: date,
    end_date: date,
    exceptions: dict[str, object] | None = None,
    *,
    range_start_utc: datetime | None = None,
    range_end_utc: datetime | None = None,
    visible_start_date: date | None = None,
    visible_end_date: date | None = None,
) -> list[dict]:
    """Return bounded, effective occurrences overlapping the requested date/instant range."""
    if end_date <= start_date:
        return []
    if (end_date - start_date).days > 100:
        raise ValueError("Recurrence expansion range cannot exceed the bounded calendar window")
    rule = series.recurrence or {}
    until = date.fromisoformat(rule["until"]) if rule.get("until") else None
    count_limit = int(rule["count"]) if rule.get("count") else None
    zone = ZoneInfo(series.timezone_name)
    exceptions = exceptions or {}
    visible_start_date = visible_start_date or start_date
    visible_end_date = visible_end_date or end_date
    rows = []
    row_keys = set()
    seen_keys = set()
    actual_count = 0
    examined = 0
    day = series.starts_on
    while day < end_date:
        examined += 1
        if examined > MAX_CANDIDATE_DAYS:
            raise ValueError("Recurrence series exceeds safe expansion horizon")
        if until and day > until:
            break
        if matches_occurrence(series, day):
            key_time = getattr(series, "occurrence_key_time", None) or series.starts_local_time
            key = occurrence_key(day, key_time)
            if series.starts_local_time:
                start_at = _resolve_wall(day, series.starts_local_time, zone, getattr(series, "fold_policy", 0))
                if start_at is None:
                    day += timedelta(days=1)
                    continue
                end_at = start_at + timedelta(minutes=int(series.duration_minutes))
            else:
                start_at = end_at = None
            actual_count += 1
            if count_limit and actual_count > count_limit:
                break
            exception = exceptions.get(key)
            seen_keys.add(key)
            if exception and exception.canceled:
                day += timedelta(days=1)
                continue
            override = (exception.override or {}) if exception else {}
            occurrence = {
                "occurrence_key": key,
                "date": day,
                "starts_at": start_at,
                "ends_at": end_at,
                "starts_on": day if not series.starts_local_time else None,
                "ends_on": day + timedelta(days=int(series.all_day_days or 1)) if not series.starts_local_time else None,
                "title": override.get("title", series.title),
                "description": override.get("description", series.description),
                "private_note": override.get("private_note", series.private_note),
                "color_token": override.get("color_token", series.color_token),
                "status": override.get("status", series.status),
                "timezone_name": series.timezone_name,
                "blocks_availability": series.blocks_availability,
                "revision": exception.revision if exception else series.revision,
                "exception_id": exception.id if exception else None,
            }
            if exception and override.get("starts_at"):
                occurrence["starts_at"] = datetime.fromisoformat(override["starts_at"].replace("Z", "+00:00")).astimezone(UTC)
                occurrence["ends_at"] = datetime.fromisoformat(override["ends_at"].replace("Z", "+00:00")).astimezone(UTC)
                occurrence["timezone_name"] = override.get("timezone", series.timezone_name)
                occurrence["date"] = occurrence["starts_at"].astimezone(ZoneInfo(occurrence["timezone_name"])).date()
            elif exception and (override.get("start_date") or override.get("starts_on")):
                occurrence["starts_on"] = date.fromisoformat(override.get("start_date") or override.get("starts_on"))
                occurrence["ends_on"] = date.fromisoformat(override.get("end_date") or override.get("ends_on"))
                occurrence["date"] = occurrence["starts_on"]
            if occurrence["starts_at"]:
                overlaps = (
                    occurrence["starts_at"] < range_end_utc and occurrence["ends_at"] > range_start_utc
                    if range_start_utc is not None and range_end_utc is not None
                    else visible_start_date <= occurrence["date"] < visible_end_date
                )
            else:
                overlaps = occurrence["starts_on"] < visible_end_date and occurrence["ends_on"] > visible_start_date
            if overlaps:
                rows.append(occurrence)
                row_keys.add(key)
                if len(rows) >= MAX_OCCURRENCES:
                    break
        day += timedelta(days=1)

    # A moved exception can land in this range even when its original occurrence
    # key is outside the requested range. Project that effective time as well.
    for key, exception in exceptions.items():
        if key in seen_keys or key in row_keys or exception.canceled or len(rows) >= MAX_OCCURRENCES:
            continue
        try:
            original_day = date.fromisoformat(key.split("T", 1)[0])
        except ValueError:
            continue
        if not occurrence_is_generated(series, original_day):
            continue
        override = exception.override or {}
        if override.get("starts_at"):
            start_at = datetime.fromisoformat(override["starts_at"].replace("Z", "+00:00")).astimezone(UTC)
            end_at = datetime.fromisoformat(override["ends_at"].replace("Z", "+00:00")).astimezone(UTC)
            occurrence_zone = override.get("timezone", series.timezone_name)
            overlaps = (start_at < range_end_utc and end_at > range_start_utc) if range_start_utc and range_end_utc else visible_start_date <= start_at.astimezone(ZoneInfo(occurrence_zone)).date() < visible_end_date
            if not overlaps:
                continue
            start_on = end_on = None
            effective_day = start_at.astimezone(ZoneInfo(occurrence_zone)).date()
        elif override.get("start_date") or override.get("starts_on"):
            start_on = date.fromisoformat(override.get("start_date") or override.get("starts_on"))
            end_on = date.fromisoformat(override.get("end_date") or override.get("ends_on"))
            if not (start_on < visible_end_date and end_on > visible_start_date):
                continue
            start_at = end_at = None
            effective_day = start_on
            occurrence_zone = series.timezone_name
        else:
            continue
        rows.append({
            "occurrence_key": key, "date": effective_day, "starts_at": start_at, "ends_at": end_at,
            "starts_on": start_on, "ends_on": end_on,
            "title": override.get("title", series.title), "description": override.get("description", series.description),
            "private_note": override.get("private_note", series.private_note), "color_token": override.get("color_token", series.color_token),
            "status": override.get("status", series.status), "timezone_name": occurrence_zone,
            "blocks_availability": series.blocks_availability, "revision": exception.revision,
            "exception_id": exception.id,
        })
    return rows


def dst_gap_occurrences(series, start_date: date, end_date: date, limit: int = 50) -> list[str]:
    """Return stable keys skipped by a DST gap in the requested local-date range."""
    if not series.starts_local_time:
        return []
    zone = ZoneInfo(series.timezone_name)
    day = max(start_date, series.starts_on)
    result = []
    while day < end_date and len(result) < limit:
        if matches_occurrence(series, day) and _resolve_wall(day, series.starts_local_time, zone, getattr(series, "fold_policy", 0)) is None:
            key_time = getattr(series, "occurrence_key_time", None) or series.starts_local_time
            result.append(occurrence_key(day, key_time))
        day += timedelta(days=1)
    return result


def count_actual_occurrences(series, end_date_exclusive: date) -> int:
    """Count real instances before a local date, including DST gap semantics."""
    zone = ZoneInfo(series.timezone_name)
    count = 0
    examined = 0
    day = series.starts_on
    while day < end_date_exclusive:
        examined += 1
        if examined > MAX_CANDIDATE_DAYS:
            raise ValueError("Series split exceeds safe expansion horizon")
        if matches_occurrence(series, day):
            if not series.starts_local_time or _resolve_wall(day, series.starts_local_time, zone, getattr(series, "fold_policy", 0)) is not None:
                count += 1
        day += timedelta(days=1)
    return count


def occurrence_is_generated(series, day: date) -> bool:
    rule = series.recurrence or {}
    until = date.fromisoformat(rule["until"]) if rule.get("until") else None
    if day < series.starts_on or (until and day > until) or not matches_occurrence(series, day):
        return False
    if series.starts_local_time and _resolve_wall(day, series.starts_local_time, ZoneInfo(series.timezone_name), getattr(series, "fold_policy", 0)) is None:
        return False
    if rule.get("count") is not None:
        return count_actual_occurrences(series, day + timedelta(days=1)) <= int(rule["count"])
    return True
