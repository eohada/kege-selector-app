from __future__ import annotations

import datetime as dt
import logging
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy.orm.attributes import flag_modified

from app.models import db, User, UserProfile

logger = logging.getLogger(__name__)

_RU_MONTHS_SHORT = (
    "",
    "янв",
    "фев",
    "мар",
    "апр",
    "мая",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)


def resolve_user_tz_name(user_id: int | None) -> str:
    if user_id:
        try:
            profile = UserProfile.query.filter_by(user_id=int(user_id)).first()
            tz = (getattr(profile, "timezone", None) or "").strip()
            if tz:
                ZoneInfo(tz)
                return tz
        except Exception:
            pass
    return "Europe/Moscow"


def _get_zone(tz_name: str | None) -> ZoneInfo:
    if tz_name:
        try:
            return ZoneInfo(str(tz_name).strip())
        except Exception:
            pass
    return ZoneInfo("Europe/Moscow")


def parse_reminder_due_utc(raw_value: str | None, tz_name: str = "Europe/Moscow") -> dt.datetime | None:
    """Parse reminder due value into timezone-aware UTC datetime.

    Supports:
    - ISO-8601 with Z or explicit offset (e.g. '2026-12-24T09:00:00Z')
    - Local wall-clock 'YYYY-MM-DDTHH:MM' interpreted in tz_name
    - Date-only 'YYYY-MM-DD' interpreted as 09:00 in tz_name
    """
    text = str(raw_value or "").strip()
    if not text:
        return None
    tz = _get_zone(tz_name)
    try:
        if text.endswith("Z"):
            parsed = dt.datetime.fromisoformat(text[:-1] + "+00:00")
            return parsed.astimezone(dt.timezone.utc)
        if "T" in text:
            parsed = dt.datetime.fromisoformat(text)
            if parsed.tzinfo is not None:
                return parsed.astimezone(dt.timezone.utc)
            return parsed.replace(tzinfo=tz).astimezone(dt.timezone.utc)
        if len(text) == 10 and text[4] == "-" and text[7] == "-":
            d = dt.date.fromisoformat(text)
            return dt.datetime(d.year, d.month, d.day, 9, 0, tzinfo=tz).astimezone(dt.timezone.utc)
    except Exception:
        return None
    return None


def format_dt_in_tz(value: dt.datetime | str | None, tz_name: str = "Europe/Moscow") -> str:
    """Format a datetime/ISO string as '24 дек, 16:00' in the given IANA timezone."""
    if not value:
        return ""
    tz = _get_zone(tz_name)
    if isinstance(value, str):
        parsed = parse_reminder_due_utc(value, tz_name)
        if not parsed:
            return value
        local_dt = parsed.astimezone(tz)
    else:
        if value.tzinfo is None:
            local_dt = value.replace(tzinfo=dt.timezone.utc).astimezone(tz)
        else:
            local_dt = value.astimezone(tz)
    month_label = _RU_MONTHS_SHORT[local_dt.month]
    return f"{local_dt.day} {month_label}, {local_dt.strftime('%H:%M')}"


def is_demo_or_test_lesson(lesson: Any) -> bool:
    """Return True if the lesson belongs to a demo/test student or is a copied test lesson."""
    topic = str(getattr(lesson, "topic", None) or "").strip().lower()
    if "(копия)" in topic or "(copy)" in topic:
        return True
    student = getattr(lesson, "student", None)
    if student is None:
        return False
    if bool(getattr(student, "is_demo", False)) or bool(getattr(student, "is_test", False)):
        return True
    user = getattr(student, "user", None)
    if user is not None:
        if bool(getattr(user, "is_demo_user", False)) or bool(getattr(user, "is_test_user", False)):
            return True
        role = str(getattr(user, "role", "") or "").lower()
        if role in {"demo", "test", "creator_student"}:
            return True
        uname = str(getattr(user, "username", "") or "").lower()
        if uname.startswith("demo_") or uname.startswith("test_") or "creator_student" in uname:
            return True
    s_name = str(getattr(student, "name", "") or "").lower()
    if "(копия)" in s_name or "(тест)" in s_name or "(demo)" in s_name:
        return True
    return False


def format_lesson_option(lesson: Any, tz_name: str = "Europe/Moscow") -> dict[str, Any]:
    student = getattr(lesson, "student", None)
    student_name = ""
    if student is not None:
        student_name = (getattr(student, "name", None) or "").strip()
        if not student_name and getattr(student, "user", None):
            u = student.user
            student_name = (getattr(u, "full_name", None) or getattr(u, "username", None) or "").strip()
    if not student_name:
        student_name = "Без ученика"

    subject = (
        getattr(lesson, "subject", None)
        or (getattr(student, "subject", None) if student else None)
        or ""
    ).strip()
    topic = (getattr(lesson, "topic", None) or "").strip() or f"Урок #{lesson.lesson_id}"
    date_val = getattr(lesson, "lesson_date", None)
    date_str = format_dt_in_tz(date_val, tz_name) if date_val else ""

    parts = [student_name]
    if subject:
        parts.append(subject)
    if date_str:
        parts.append(date_str)
    label = f"{' · '.join(parts)} — {topic}"

    return {
        "lesson_id": int(lesson.lesson_id),
        "title": topic,
        "student_name": student_name,
        "subject": subject,
        "date_str": date_str,
        "label": label,
        "search_text": f"{student_name} {subject} {topic} {date_str}".lower(),
    }


def _in_quiet_hours(user_id: int, now_utc: dt.datetime, tz_name: str) -> bool:
    try:
        profile = UserProfile.query.filter_by(user_id=int(user_id)).first()
        if not profile:
            return False
        start = getattr(profile, "tg_quiet_hours_start", None)
        end = getattr(profile, "tg_quiet_hours_end", None)
        if start is None or end is None:
            return False
        local_hour = now_utc.astimezone(_get_zone(tz_name)).hour
        start_h = int(start) if isinstance(start, (int, float)) else int(str(start).split(":")[0])
        end_h = int(end) if isinstance(end, (int, float)) else int(str(end).split(":")[0])
        if start_h == end_h:
            return False
        if start_h < end_h:
            return start_h <= local_hour < end_h
        return local_hour >= start_h or local_hour < end_h
    except Exception:
        return False


def process_sandbox_workspace_reminders(
    *,
    now_utc: dt.datetime | None = None,
    limit: int = 50,
    base_url: str = "https://boostudy.ru",
) -> dict[str, int]:
    """Scan active SandboxWorkspaces with due reminders and enqueue Telegram deliveries."""
    from app.sandbox.models import SandboxWorkspace
    from app.telegram.delivery import enqueue_delivery

    now = (now_utc or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    rows = (
        SandboxWorkspace.query.filter(SandboxWorkspace.deleted_at.is_(None))
        .order_by(SandboxWorkspace.updated_at.desc())
        .limit(500)
        .all()
    )
    enqueued = 0
    skipped = 0
    errors = 0

    for ws in rows:
        if enqueued >= limit:
            break
        state = ws.document_state if isinstance(ws.document_state, dict) else {}
        meta = state.get("workspace_meta") if isinstance(state.get("workspace_meta"), dict) else {}
        reminder_text = str(meta.get("reminder_text") or "").strip()
        due_raw = str(meta.get("reminder_due_at") or "").strip()
        if not reminder_text or not due_raw:
            continue

        tz_name = resolve_user_tz_name(ws.owner_user_id)
        due_utc = parse_reminder_due_utc(due_raw, tz_name)
        if due_utc is None or due_utc > now:
            skipped += 1
            continue

        remind_at_iso = due_utc.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        dedupe_key = f"sandbox_workspace_reminder:{ws.id}:{remind_at_iso}"
        if meta.get("reminder_sent_key") == dedupe_key:
            skipped += 1
            continue

        if _in_quiet_hours(ws.owner_user_id, now, tz_name):
            skipped += 1
            continue

        owner = db.session.get(User, int(ws.owner_user_id))
        if not owner:
            skipped += 1
            continue

        ws_url = f"{base_url.rstrip('/')}/sandbox/workspace/{ws.id}"
        due_label = format_dt_in_tz(due_utc, tz_name)
        msg_text = (
            f"🔔 Напоминание о пространстве\n"
            f"📌 {ws.name}\n"
            f"📝 {reminder_text}\n"
            f"🕒 {due_label}"
        )
        reply_markup = {
            "inline_keyboard": [
                [{"text": "Открыть пространство", "url": ws_url}]
            ]
        }

        try:
            enqueue_delivery(
                ws.owner_user_id,
                msg_text,
                kind="generic",
                dedupe_key=dedupe_key,
                reply_markup=reply_markup,
                meta={"workspace_id": int(ws.id), "remind_at": remind_at_iso},
            )
            new_state = dict(state)
            new_meta = dict(meta)
            new_meta["reminder_sent_at"] = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            new_meta["reminder_sent_key"] = dedupe_key
            new_state["workspace_meta"] = new_meta
            ws.document_state = new_state
            flag_modified(ws, "document_state")
            db.session.commit()
            enqueued += 1
        except Exception as exc:
            db.session.rollback()
            logger.exception("Failed to enqueue workspace reminder for ws=%s: %s", ws.id, exc)
            errors += 1

    return {"enqueued": enqueued, "skipped": skipped, "errors": errors}
