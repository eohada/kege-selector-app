"""Private API for server-owned TimeSpace reminders and in-app receipts."""
from __future__ import annotations

import uuid
import hashlib
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, jsonify, request, session
from flask_login import current_user, login_required
from sqlalchemy import desc, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.models import ReminderDelivery, ReminderSchedule, TimeSpaceReminderPreference, UserNotification, db
from app.timespace.flags import reminders_enabled
from app.timespace.recurrence import validate_recurrence
from app.timespace.reminder_engine import enqueue_outbox, snooze_delivery
from app.timespace.reminder_sources import resolve_target
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import UTC, format_utc_iso_z, is_valid_timezone, utc_now


reminder_bp = Blueprint("timespace_reminders", __name__, url_prefix="/api/timespace")
ALLOWED_TARGETS = {"standalone", "personal_event", "personal_series", "personal_task", "planned_task_block", "study_session", "lesson", "homework_deadline"}


def _error(message: str, status: int = 400):
    return jsonify({"success": False, "error": message}), status


def _enabled_error():
    if not reminders_enabled():
        return _error("TimeSpace reminders are not enabled", 404)
    if session.get("impersonator_id") is not None or session.get("is_impersonating"):
        return _error("Личные напоминания недоступны в режиме имперсонации.", 403)
    return None


def _zone(value: str | None) -> str:
    name = value or effective_timezone_name(current_user)
    if not is_valid_timezone(name):
        raise ValueError("Укажите корректный часовой пояс IANA.")
    return ZoneInfo(name).key


def _wall_datetime(local_date: str, local_time: str, timezone_name: str, fold_value=None) -> datetime:
    day = date.fromisoformat(local_date)
    at = time.fromisoformat(local_time)
    wall = datetime.combine(day, at)
    zone = ZoneInfo(timezone_name)
    folds = [int(fold_value)] if fold_value in (0, 1, "0", "1") else [0, 1]
    candidates = []
    for fold in folds:
        candidate = wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) == wall and candidate not in candidates:
            candidates.append(candidate)
    if not candidates:
        raise ValueError("Такого местного времени нет из-за перехода часового пояса.")
    return min(candidates)


def _parse_time(value: str | None) -> time:
    if not value:
        raise ValueError("Укажите время.")
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Время должно быть в формате ЧЧ:ММ.") from exc


def _schedule_json(row: ReminderSchedule) -> dict:
    return {
        "id": row.schedule_id,
        "target": {"type": row.target_type, "id": row.target_id, "occurrence_key": row.occurrence_key, "applies_to": row.applies_to},
        "rule": {"kind": row.rule_kind, "anchor": row.relative_anchor, "offset_seconds": row.offset_seconds,
                 "days_offset": row.day_offset, "local_time": row.local_time.isoformat(timespec="minutes") if row.local_time else None,
                 "absolute_at": format_utc_iso_z(row.absolute_at) if row.absolute_at else None,
                 "repeat": row.repeat_rule, "timezone": row.timezone_name},
        "title": row.title, "note": row.note, "channel": row.channel,
        "is_active": bool(row.is_active), "generation": row.generation, "revision": row.revision,
    }


def _target_from_payload(data: dict, owner_id: int, base: ReminderSchedule | None = None) -> tuple[str, int | None, str | None, str]:
    target_type = str(data.get("target_type", base.target_type if base else "standalone")).strip()
    if target_type not in ALLOWED_TARGETS:
        raise ValueError("Этот источник напоминаний не поддерживается.")
    if target_type == "standalone":
        if data.get("target_id") is not None or data.get("occurrence_key"):
            raise ValueError("Самостоятельное напоминание не может ссылаться на источник.")
        return target_type, None, None, "single"
    try:
        target_id = int(data.get("target_id", base.target_id if base else None))
    except (TypeError, ValueError) as exc:
        raise ValueError("Не удалось определить связанный объект.") from exc
    raw_occurrence = data.get("occurrence_key", base.occurrence_key if base else None)
    occurrence = str(raw_occurrence).strip() if raw_occurrence else None
    applies_to = str(data.get("applies_to", base.applies_to if base else "single"))
    if target_type == "personal_series":
        if applies_to not in {"single", "series"} or ((applies_to == "single") != bool(occurrence)):
            raise ValueError("Для серии укажите один экземпляр или всю серию.")
    elif applies_to != "single" or occurrence:
        raise ValueError("Повторение источника поддерживается только для личной серии.")
    return target_type, target_id, occurrence, applies_to


def _rule_values(data: dict, *, owner_id: int, target_type: str, target_id: int | None,
                 occurrence: str | None, applies_to: str, base: ReminderSchedule | None = None) -> dict:
    rule_kind = str(data.get("rule_kind", base.rule_kind if base else "absolute")).strip()
    if rule_kind not in {"absolute", "relative"}:
        raise ValueError("Выберите абсолютное или относительное напоминание.")
    timezone_name = _zone(data.get("timezone", base.timezone_name if base else None))
    if str(data.get("channel", base.channel if base else "in_app")) != "in_app":
        raise ValueError("В Phase III доступен только внутренний канал BooStudy.")
    title = str(data.get("title", base.title if base else "") or "").strip()
    note = str(data.get("note", base.note if base else "") or "").strip()
    if len(title) > 200 or len(note) > 1000:
        raise ValueError("Название ограничено 200 символами, заметка — 1000.")
    if target_type == "standalone" and not title:
        raise ValueError("Самостоятельному напоминанию нужно название.")
    values = {"owner_user_id": owner_id, "target_type": target_type, "target_id": target_id,
              "occurrence_key": occurrence, "applies_to": applies_to, "rule_kind": rule_kind,
              "timezone_name": timezone_name, "title": title or None, "note": note or None,
              "channel": "in_app", "relative_anchor": None, "offset_seconds": None,
              "day_offset": None, "local_time": None, "absolute_at": None, "repeat_rule": None}
    if rule_kind == "absolute":
        if applies_to == "series":
            raise ValueError("Для всей серии задайте относительное напоминание.")
        if base and not any(key in data for key in ("local_date", "local_time", "absolute_at")):
            values["absolute_at"] = base.absolute_at
            values["repeat_rule"] = base.repeat_rule
        elif data.get("absolute_at"):
            stamp = datetime.fromisoformat(str(data["absolute_at"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("absolute_at должен содержать смещение часового пояса.")
            values["absolute_at"] = stamp.astimezone(UTC)
        else:
            values["absolute_at"] = _wall_datetime(str(data.get("local_date") or ""), str(data.get("local_time") or ""), timezone_name, data.get("fold"))
        repeat = data.get("repeat_rule", base.repeat_rule if base else None)
        if repeat:
            if target_type != "standalone":
                raise ValueError("Отдельный recurrence разрешён только самостоятельному напоминанию.")
            local = values["absolute_at"].astimezone(ZoneInfo(timezone_name))
            values["repeat_rule"] = validate_recurrence(repeat, local.date())
    else:
        if target_type == "standalone":
            raise ValueError("Самостоятельное напоминание задаётся конкретным временем.")
        if data.get("repeat_rule") or (base and base.repeat_rule):
            raise ValueError("Связанные напоминания повторяются вместе с серией.")
        anchor = str(data.get("relative_anchor", base.relative_anchor if base else "start"))
        if anchor not in {"start", "deadline", "date"}:
            raise ValueError("Выберите начало, дедлайн или локальную дату.")
        values["relative_anchor"] = anchor
        if anchor == "date":
            try:
                days = int(data.get("day_offset", base.day_offset if base else -1))
            except (TypeError, ValueError) as exc:
                raise ValueError("Смещение даты должно быть целым числом.") from exc
            if abs(days) > 366:
                raise ValueError("Смещение даты ограничено одним годом.")
            values["day_offset"] = days
            values["local_time"] = _parse_time(data.get("local_time", base.local_time.isoformat(timespec="minutes") if base and base.local_time else "09:00"))
        else:
            try:
                offset = int(data.get("offset_seconds", base.offset_seconds if base else -1800))
            except (TypeError, ValueError) as exc:
                raise ValueError("Интервал задаётся количеством секунд.") from exc
            if abs(offset) > 366 * 86400:
                raise ValueError("Интервал не может превышать один год.")
            values["offset_seconds"] = offset
    return values


def _check_target(schedule: ReminderSchedule) -> None:
    if schedule.target_type == "standalone":
        return
    now = utc_now()
    if schedule.target_type == "personal_series" and schedule.applies_to == "series":
        from app.models import PersonalEventSeries
        series = PersonalEventSeries.query.filter_by(id=schedule.target_id, owner_user_id=schedule.owner_user_id, deleted_at=None, archived_at=None).first()
        if not series:
            raise LookupError("Серия не найдена или недоступна.")
        if schedule.rule_kind == "relative" and ((schedule.relative_anchor == "start") != bool(series.starts_local_time)):
            raise ValueError("Правило времени не соответствует виду повторяющейся серии.")
        if schedule.rule_kind == "relative" and schedule.relative_anchor == "date" and series.starts_local_time:
            raise ValueError("Для серии с точным временем выберите начало, а не дату.")
        return
    occurrences = resolve_target(schedule, now=now, end_at=now + timedelta(days=45))
    if occurrences is None:
        raise LookupError("Источник не найден или недоступен.")
    if not occurrences:
        raise ValueError("У выбранного источника нет подходящего будущего времени.")
    if schedule.rule_kind == "relative":
        if schedule.relative_anchor == "start" and any(item.starts_at is None for item in occurrences):
            raise ValueError("Источник не содержит времени начала.")
        if schedule.relative_anchor == "deadline" and any(item.deadline_at is None for item in occurrences):
            raise ValueError("У источника нет активного дедлайна.")
        if schedule.relative_anchor == "date" and any(item.local_date is None for item in occurrences):
            raise ValueError("Источник не является событием с локальной датой.")


def _form_values(data: dict, owner_id: int, base: ReminderSchedule | None = None) -> dict:
    target_type, target_id, occurrence, applies_to = _target_from_payload(data, owner_id, base)
    values = _rule_values(data, owner_id=owner_id, target_type=target_type, target_id=target_id,
                          occurrence=occurrence, applies_to=applies_to, base=base)
    probe = ReminderSchedule(schedule_id=base.schedule_id if base else str(uuid.uuid4()), **values)
    _check_target(probe)
    return values


@reminder_bp.before_request
@login_required
def protect_reminders():
    return _enabled_error()


@reminder_bp.get("/reminders")
def list_reminders():
    query = ReminderSchedule.query.filter_by(owner_user_id=int(current_user.id), deleted_at=None)
    target_type = request.args.get("target_type")
    target_id = request.args.get("target_id")
    occurrence = request.args.get("occurrence_key")
    if target_type:
        query = query.filter_by(target_type=target_type)
    if target_id:
        try:
            query = query.filter_by(target_id=int(target_id))
        except ValueError:
            return _error("target_id должен быть числом.")
    if occurrence is not None:
        if target_type == "personal_series":
            query = query.filter(or_(ReminderSchedule.occurrence_key == occurrence, ReminderSchedule.applies_to == "series"))
        else:
            query = query.filter_by(occurrence_key=occurrence)
    rows = query.order_by(ReminderSchedule.created_at, ReminderSchedule.schedule_id).limit(100).all()
    return jsonify({"success": True, "items": [_schedule_json(row) for row in rows]})


@reminder_bp.post("/reminders")
def create_reminder():
    data = request.get_json(silent=True) or {}
    key = (request.headers.get("Idempotency-Key") or data.get("idempotency_key") or "").strip()
    if len(key) > 80:
        return _error("Idempotency-Key слишком длинный.")
    fingerprint = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")).hexdigest()
    if key:
        existing = ReminderSchedule.query.filter_by(owner_user_id=int(current_user.id), idempotency_key=key, deleted_at=None).first()
        if existing:
            if existing.request_fingerprint != fingerprint:
                return _error("Idempotency-Key уже использован для другого запроса.", 409)
            return jsonify({"success": True, "item": _schedule_json(existing), "idempotent_replay": True}), 200
    try:
        values = _form_values(data, int(current_user.id))
    except LookupError as exc:
        return _error(str(exc), 404)
    except (ValueError, TypeError) as exc:
        return _error(str(exc))
    row = ReminderSchedule(schedule_id=str(uuid.uuid4()), idempotency_key=key or None,
                           request_fingerprint=fingerprint if key else None, **values)
    db.session.add(row)
    db.session.flush()
    enqueue_outbox(event_type="schedule_changed", target_type="schedule", owner_user_id=int(current_user.id), schedule_id=row.schedule_id)
    try:
        db.session.commit()
    except IntegrityError:
        current_app.logger.exception("TimeSpace reminder insert failed")
        db.session.rollback()
        if key:
            existing = ReminderSchedule.query.filter_by(owner_user_id=int(current_user.id), idempotency_key=key, deleted_at=None).first()
            if existing:
                if existing.request_fingerprint != fingerprint:
                    return _error("Idempotency-Key уже использован для другого запроса.", 409)
                return jsonify({"success": True, "item": _schedule_json(existing), "idempotent_replay": True}), 200
        return _error("Напоминание не удалось сохранить из-за конфликта.", 409)
    return jsonify({"success": True, "item": _schedule_json(row)}), 201


@reminder_bp.patch("/reminders/<schedule_id>")
def update_reminder(schedule_id: str):
    row = ReminderSchedule.query.filter_by(
        schedule_id=schedule_id, owner_user_id=int(current_user.id), deleted_at=None,
    ).with_for_update().first()
    if not row:
        return _error("Напоминание не найдено.", 404)
    data = request.get_json(silent=True) or {}
    try:
        expected_revision = int(data.get("revision", -1))
    except (TypeError, ValueError):
        return _error("Не удалось проверить версию напоминания.", 409)
    if expected_revision != row.revision:
        return _error("Напоминание изменилось в другой вкладке. Обновите данные.", 409)
    try:
        values = _form_values(data, int(current_user.id), base=row)
    except LookupError as exc:
        return _error(str(exc), 404)
    except (ValueError, TypeError) as exc:
        return _error(str(exc))
    for key, value in values.items():
        if key != "owner_user_id":
            setattr(row, key, value)
    if "is_active" in data:
        if not isinstance(data["is_active"], bool):
            return _error("is_active должен быть логическим значением.")
        row.is_active = data["is_active"]
    row.revision += 1
    enqueue_outbox(event_type="schedule_replaced", target_type="schedule", owner_user_id=int(current_user.id), schedule_id=row.schedule_id)
    try:
        db.session.commit()
    except StaleDataError:
        db.session.rollback()
        return _error("Напоминание изменилось параллельно. Обновите данные.", 409)
    return jsonify({"success": True, "item": _schedule_json(row)})


@reminder_bp.delete("/reminders/<schedule_id>")
def delete_reminder(schedule_id: str):
    row = ReminderSchedule.query.filter_by(
        schedule_id=schedule_id, owner_user_id=int(current_user.id), deleted_at=None,
    ).with_for_update().first()
    if not row:
        return _error("Напоминание не найдено.", 404)
    data = request.get_json(silent=True) or {}
    try:
        if int(data.get("revision", -1)) != row.revision:
            return _error("Напоминание изменилось. Обновите список.", 409)
    except (TypeError, ValueError):
        return _error("Укажите текущую версию напоминания.", 409)
    row.deleted_at = utc_now()
    row.is_active = False
    row.revision += 1
    enqueue_outbox(event_type="schedule_changed", target_type="schedule", owner_user_id=int(current_user.id), schedule_id=row.schedule_id)
    db.session.commit()
    return jsonify({"success": True})


@reminder_bp.get("/reminder-preferences")
def get_reminder_preferences():
    row = TimeSpaceReminderPreference.query.filter_by(owner_user_id=int(current_user.id)).first()
    if not row:
        return jsonify({"success": True, "item": {
            "in_app_enabled": True, "quiet_hours_enabled": False,
            "quiet_start": None, "quiet_end": None,
            "timezone": effective_timezone_name(current_user), "revision": 0,
        }})
    return jsonify({"success": True, "item": {
        "in_app_enabled": bool(row.in_app_enabled), "quiet_hours_enabled": bool(row.quiet_hours_enabled),
        "quiet_start": row.quiet_start.isoformat(timespec="minutes") if row.quiet_start else None,
        "quiet_end": row.quiet_end.isoformat(timespec="minutes") if row.quiet_end else None,
        "timezone": row.timezone_name, "revision": row.revision,
    }})


@reminder_bp.put("/reminder-preferences")
def put_reminder_preferences():
    data = request.get_json(silent=True) or {}
    owner_id = int(current_user.id)
    row = TimeSpaceReminderPreference.query.filter_by(owner_user_id=owner_id).with_for_update().first()
    if row is None:
        row = TimeSpaceReminderPreference(owner_user_id=owner_id)
        db.session.add(row)
        db.session.flush()
    else:
        try:
            if int(data.get("revision", -1)) != row.revision:
                return _error("Настройки изменились в другой вкладке. Обновите данные.", 409)
        except (TypeError, ValueError):
            return _error("Не удалось проверить версию настроек.", 409)
    enabled = data.get("in_app_enabled", row.in_app_enabled)
    quiet_enabled = data.get("quiet_hours_enabled", row.quiet_hours_enabled)
    if not isinstance(enabled, bool) or not isinstance(quiet_enabled, bool):
        return _error("Настройки должны содержать логические значения.")
    try:
        timezone_name = _zone(data.get("timezone", row.timezone_name))
        start_value = data.get("quiet_start", row.quiet_start.isoformat(timespec="minutes") if row.quiet_start else None)
        end_value = data.get("quiet_end", row.quiet_end.isoformat(timespec="minutes") if row.quiet_end else None)
        start = _parse_time(start_value) if start_value else None
        end = _parse_time(end_value) if end_value else None
    except ValueError as exc:
        return _error(str(exc))
    if quiet_enabled and (start is None or end is None or start == end):
        return _error("Для тихих часов укажите разные время начала и окончания.")
    row.in_app_enabled = enabled
    row.quiet_hours_enabled = quiet_enabled
    row.quiet_start = start
    row.quiet_end = end
    row.timezone_name = timezone_name
    row.revision += 1
    enqueue_outbox(event_type="preferences_changed", target_type="owner_preferences", owner_user_id=owner_id)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return _error("Настройки не удалось сохранить. Обновите страницу.", 409)
    return get_reminder_preferences()


@reminder_bp.get("/reminder-notifications")
def list_reminder_notifications():
    rows = UserNotification.query.filter_by(
        user_id=int(current_user.id), kind="timespace_reminder",
    ).order_by(desc(UserNotification.created_at), desc(UserNotification.notification_id)).limit(50).all()
    items = []
    for row in rows:
        meta = row.meta if isinstance(row.meta, dict) else {}
        delivery_id = meta.get("reminder_delivery_id")
        created_at = row.created_at
        if created_at and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        items.append({
            "id": row.notification_id, "title": row.title, "body": row.body,
            "link_url": row.link_url or "/schedule", "is_read": bool(row.is_read),
            "created_at": format_utc_iso_z(created_at) if created_at else None,
            "delivery_id": delivery_id,
        })
    return jsonify({"success": True, "items": items})


@reminder_bp.post("/reminder-notifications/<int:notification_id>/read")
def mark_reminder_notification_read(notification_id: int):
    row = UserNotification.query.filter_by(
        notification_id=notification_id, user_id=int(current_user.id), kind="timespace_reminder",
    ).first()
    if not row:
        return _error("Уведомление не найдено.", 404)
    row.is_read = True
    db.session.commit()
    return jsonify({"success": True})


@reminder_bp.post("/reminder-notifications/read-all")
def mark_all_reminder_notifications_read():
    updated = UserNotification.query.filter_by(
        user_id=int(current_user.id), kind="timespace_reminder", is_read=False,
    ).update({"is_read": True}, synchronize_session=False)
    db.session.commit()
    return jsonify({"success": True, "updated": int(updated or 0)})


@reminder_bp.post("/reminder-deliveries/<delivery_id>/snooze")
def snooze_reminder_notification(delivery_id: str):
    data = request.get_json(silent=True) or {}
    try:
        snooze_at = None
        if data.get("snooze_at"):
            parsed = datetime.fromisoformat(str(data["snooze_at"]).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                return _error("Время отложения должно содержать часовой пояс.")
            snooze_at = parsed.astimezone(UTC)
        elif data.get("local_date") and data.get("local_time"):
            timezone_name = _zone(data.get("timezone"))
            snooze_at = _wall_datetime(str(data["local_date"]), str(data["local_time"]), timezone_name, data.get("fold"))
        minutes = data.get("minutes")
        row = snooze_delivery(int(current_user.id), delivery_id, minutes=minutes, snooze_at=snooze_at)
    except LookupError as exc:
        return _error(str(exc), 404)
    except (ValueError, TypeError) as exc:
        return _error(str(exc))
    return jsonify({"success": True, "delivery": {
        "id": row.delivery_id, "due_at": format_utc_iso_z(row.due_at), "status": row.status,
    }})
