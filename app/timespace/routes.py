from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from flask import Blueprint, current_app, jsonify, request, session
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.models import Assignment, PersonalCalendar, PersonalEvent, PersonalEventException, PersonalEventSeries, PersonalTask, PlannedTaskBlock, Student, StudySession, Submission, db
from app.timespace.recurrence import count_actual_occurrences, expand_series, occurrence_is_generated, occurrence_key, validate_recurrence
from app.timespace.flags import personal_domain_enabled
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import UTC, format_utc_iso_z, is_valid_timezone, parse_iso_instant, parse_local_to_utc, utc_now

timespace_bp = Blueprint("timespace", __name__, url_prefix="/api/timespace")


def feature_enabled() -> bool:
    return personal_domain_enabled()


def _error(message, status=400):
    return jsonify({"success": False, "error": message}), status


def _guard():
    if not feature_enabled():
        return _error("Personal TimeSpace is not enabled", 404)
    if session.get("impersonator_id") is not None or session.get("is_impersonating"):
        return _error("Личные данные недоступны в режиме имперсонации.", 403)
    return None


def _owner_id():
    return int(current_user.id)


def _body():
    return request.get_json(silent=True) or {}


def _idempotency_key(data):
    key = str(request.headers.get("Idempotency-Key") or data.get("idempotency_key") or "").strip()
    if not key:
        return None
    if len(key) > 80:
        raise ValueError("Idempotency-Key must be at most 80 characters")
    return key


def _idempotent_existing(model, key):
    if not key:
        return None
    return model.query.filter_by(owner_user_id=_owner_id(), idempotency_key=key).first()


def _valid_tz(value):
    zone = value or effective_timezone_name(current_user)
    if not is_valid_timezone(zone):
        raise ValueError("timezone must be a valid IANA timezone")
    return ZoneInfo(zone).key


def _parse_instant(value, zone_name, fold=None):
    if not value:
        raise ValueError("local date-time is required")
    raw = str(value).strip()
    try:
        return parse_iso_instant(raw)
    except ValueError as exc:
        if "explicit UTC offset" not in str(exc):
            raise
    parsed = datetime.fromisoformat(raw)
    return parse_local_to_utc(
        parsed.date().isoformat(), parsed.time().isoformat(timespec="minutes"), zone_name,
        fold=fold, ambiguous_policy="reject",
    )


def _commit():
    try:
        db.session.commit()
        return None
    except IntegrityError:
        db.session.rollback()
        return _error("Запись конфликтует с уже сохранёнными данными.", 409)
    except StaleDataError:
        db.session.rollback()
        return _error("Объект изменился одновременно в другом запросе. Обновите данные.", 409)
    except Exception:
        db.session.rollback()
        current_app.logger.exception("TimeSpace transaction failed")
        return _error("Не удалось сохранить изменения.", 500)


def _sync_source_reminders(target_type: str, target_id: int) -> None:
    try:
        from app.timespace.flags import reminders_enabled
        if not reminders_enabled():
            return
        from app.timespace.reminder_engine import enqueue_outbox, process_outbox
        enqueue_outbox(
            event_type="source_changed",
            target_type=target_type,
            target_id=int(target_id),
            owner_user_id=_owner_id(),
        )
        db.session.commit()
        process_outbox(limit=25)
    except Exception:
        current_app.logger.debug("Reminder sync skipped for %s:%s", target_type, target_id, exc_info=True)


def _calendar_owned(calendar_id, owner_id=None, active=True):
    query = PersonalCalendar.query.filter_by(id=calendar_id, owner_user_id=owner_id or _owner_id(), deleted_at=None)
    if active:
        query = query.filter(PersonalCalendar.archived_at.is_(None))
    return query.first()


def _default_calendar(create=True):
    owner = _owner_id()
    row = PersonalCalendar.query.filter_by(owner_user_id=owner, is_default=True, deleted_at=None).first()
    if row and row.archived_at is None:
        return row
    if not create:
        return None
    if row:
        row.is_default = False
        db.session.flush()
    row = PersonalCalendar(owner_user_id=owner, name="Личное", color_token="blue", is_default=True)
    db.session.add(row)
    try:
        db.session.flush()
        return row
    except IntegrityError:
        db.session.rollback()
        return PersonalCalendar.query.filter_by(owner_user_id=owner, is_default=True, deleted_at=None).first()


def _calendar_json(row):
    return {"id": row.id, "name": row.name, "color_token": row.color_token, "sort_order": row.sort_order,
            "is_visible": bool(row.is_visible), "is_default": bool(row.is_default),
            "archived": row.archived_at is not None, "revision": row.revision}


def _event_json(row):
    temporal = {"kind": row.temporal_kind, "timezone": row.timezone_name}
    if row.temporal_kind in {"interval", "instant"}:
        temporal["start_at"] = format_utc_iso_z(row.starts_at)
        if row.ends_at:
            temporal["end_at"] = format_utc_iso_z(row.ends_at)
    else:
        temporal.update({"start_date": row.starts_on.isoformat(), "end_date": row.ends_on.isoformat()})
    return {"id": row.id, "calendar_id": row.calendar_id, "title": row.title, "description": row.description,
            "private_note": row.private_note, "temporal": temporal, "status": row.status,
            "color_token": row.color_token, "blocks_availability": bool(row.blocks_availability),
            "revision": row.revision, "series_id": row.series_id, "occurrence_key": row.occurrence_key}


def _task_json(row):
    return {"id": row.id, "title": row.title, "description": row.description, "checklist": row.checklist or [],
            "status": row.status, "priority": row.priority, "planned_on": row.planned_on.isoformat() if row.planned_on else None,
            "deadline_at": format_utc_iso_z(row.deadline_at) if row.deadline_at else None,
            "revision": row.revision, "calendar_id": row.calendar_id}


def _expected_revision(row, body):
    revision = body.get("revision")
    try:
        matches = revision is not None and int(revision) == int(row.revision)
    except (TypeError, ValueError):
        matches = False
    if not matches:
        return _error("Объект изменился в другой вкладке. Обновите данные и повторите действие.", 409)
    return None


@timespace_bp.before_request
@login_required
def _protect_personal_domain():
    return _guard()


@timespace_bp.get("/calendars")
def list_calendars():
    rows = PersonalCalendar.query.filter_by(owner_user_id=_owner_id(), deleted_at=None).order_by(PersonalCalendar.sort_order, PersonalCalendar.id).limit(100).all()
    return jsonify({"success": True, "items": [_calendar_json(row) for row in rows]})


@timespace_bp.post("/calendars")
def create_calendar():
    data = _body()
    try:
        idempotency_key = _idempotency_key(data)
    except ValueError as exc:
        return _error(str(exc))
    existing = _idempotent_existing(PersonalCalendar, idempotency_key)
    if existing:
        return jsonify({"success": True, "item": _calendar_json(existing), "idempotent_replay": True}), 200
    name = str(data.get("name", "")).strip()
    color = str(data.get("color_token", "blue")).strip()
    if not name or len(name) > 120 or len(color) > 32:
        return _error("Название обязательно (до 120 символов), цвет — до 32 символов.")
    if not PersonalCalendar.query.filter_by(owner_user_id=_owner_id(), is_default=True, deleted_at=None, archived_at=None).first():
        is_default = True
    else:
        is_default = False
    row = PersonalCalendar(owner_user_id=_owner_id(), name=name, color_token=color, is_default=is_default,
                           idempotency_key=idempotency_key,
                           sort_order=max([c.sort_order for c in PersonalCalendar.query.filter_by(owner_user_id=_owner_id(), deleted_at=None).all()] or [-1]) + 1)
    db.session.add(row)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        row = PersonalCalendar(owner_user_id=_owner_id(), name=name, color_token=color, is_default=False,
                               idempotency_key=idempotency_key,
                               sort_order=max([c.sort_order for c in PersonalCalendar.query.filter_by(owner_user_id=_owner_id(), deleted_at=None).all()] or [-1]) + 1)
        db.session.add(row)
    result = _commit()
    if result:
        existing = _idempotent_existing(PersonalCalendar, idempotency_key)
        if existing:
            return jsonify({"success": True, "item": _calendar_json(existing), "idempotent_replay": True}), 200
        return result
    return jsonify({"success": True, "item": _calendar_json(row)}), 201


@timespace_bp.patch("/calendars/<int:calendar_id>")
def update_calendar(calendar_id):
    row = _calendar_owned(calendar_id, active=False)
    if not row:
        return _error("Календарь не найден.", 404)
    data = _body()
    if data.get("revision") is not None:
        try:
            if int(data["revision"]) != row.revision:
                return _error("Календарь изменился в другой вкладке.", 409)
        except (TypeError, ValueError):
            return _error("revision must be an integer")
    if "name" in data:
        name = str(data["name"]).strip()
        if not name or len(name) > 120:
            return _error("Название календаря должно содержать от 1 до 120 символов.")
        row.name = name
    if "color_token" in data:
        color = str(data["color_token"]).strip()
        if not color or len(color) > 32:
            return _error("Некорректный цветовой токен.")
        old_color = row.color_token
        row.color_token = color
        if old_color != color:
            PersonalEvent.query.filter(
                PersonalEvent.owner_user_id == _owner_id(),
                PersonalEvent.calendar_id == row.id,
                PersonalEvent.deleted_at.is_(None),
                (PersonalEvent.color_token.is_(None)) | (PersonalEvent.color_token == old_color),
            ).update({"color_token": color}, synchronize_session=False)
            PersonalEventSeries.query.filter(
                PersonalEventSeries.owner_user_id == _owner_id(),
                PersonalEventSeries.calendar_id == row.id,
                PersonalEventSeries.deleted_at.is_(None),
                (PersonalEventSeries.color_token.is_(None)) | (PersonalEventSeries.color_token == old_color),
            ).update({"color_token": color}, synchronize_session=False)
    if "sort_order" in data:
        row.sort_order = max(-10000, min(10000, int(data["sort_order"])))
    if "is_visible" in data:
        row.is_visible = bool(data["is_visible"])
    if "archived" in data:
        row.archived_at = utc_now() if data["archived"] else None
        if data["archived"] and row.is_default:
            row.is_default = False
        elif not data["archived"] and not PersonalCalendar.query.filter_by(owner_user_id=_owner_id(), is_default=True, deleted_at=None).filter(PersonalCalendar.id != row.id).first():
            row.is_default = True
    row.updated_at = utc_now()
    row.revision += 1
    result = _commit()
    if result:
        return result
    return jsonify({"success": True, "item": _calendar_json(row)})


@timespace_bp.post("/events")
def create_event():
    data = _body()
    try:
        idempotency_key = _idempotency_key(data)
    except ValueError as exc:
        return _error(str(exc))
    existing = _idempotent_existing(PersonalEvent, idempotency_key)
    if existing:
        return jsonify({"success": True, "item": _event_json(existing), "idempotent_replay": True}), 200
    title = str(data.get("title", "")).strip()
    if not title or len(title) > 200:
        return _error("Название события обязательно и должно быть не длиннее 200 символов.")
    try:
        zone = _valid_tz(data.get("timezone"))
        calendar_row = _calendar_owned(int(data["calendar_id"])) if data.get("calendar_id") else _default_calendar()
        if not calendar_row:
            return _error("Календарь не найден или архивирован.", 404)
        kind = data.get("temporal_kind", "interval")
        if kind == "all_day":
            start_day = date.fromisoformat(data["start_date"])
            end_day = date.fromisoformat(data["end_date"])
            if end_day <= start_day:
                raise ValueError("end_date must be after start_date (exclusive)")
            row = PersonalEvent(owner_user_id=_owner_id(), calendar_id=calendar_row.id, title=title,
                                description=str(data.get("description", ""))[:10000] or None,
                                private_note=str(data.get("private_note", ""))[:10000] or None,
                                temporal_kind="all_day", starts_on=start_day, ends_on=end_day, timezone_name=zone,
                                color_token=data.get("color_token"), blocks_availability=False, idempotency_key=idempotency_key)
        elif kind in {"interval", "instant"}:
            start = _parse_instant(data.get("start_local"), zone, data.get("start_fold"))
            if kind == "instant":
                end = None
            else:
                end = _parse_instant(data.get("end_local"), zone, data.get("end_fold"))
                if end <= start:
                    raise ValueError("end must be after start")
            if data.get("blocks_availability"):
                return _error("Блокирование записи для личных интервалов пока отключено до транзакционной интеграции.", 409)
            row = PersonalEvent(owner_user_id=_owner_id(), calendar_id=calendar_row.id, title=title,
                                description=str(data.get("description", ""))[:10000] or None,
                                private_note=str(data.get("private_note", ""))[:10000] or None,
                                temporal_kind=kind, starts_at=start, ends_at=end, timezone_name=zone,
                                color_token=data.get("color_token"), blocks_availability=False, idempotency_key=idempotency_key)
        else:
            raise ValueError("temporal_kind must be interval, instant or all_day")
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    db.session.add(row)
    result = _commit()
    if result:
        existing = _idempotent_existing(PersonalEvent, idempotency_key)
        if existing:
            return jsonify({"success": True, "item": _event_json(existing), "idempotent_replay": True}), 200
        return result
    return jsonify({"success": True, "item": _event_json(row)}), 201


@timespace_bp.patch("/events/<int:event_id>")
def update_event(event_id):
    row = PersonalEvent.query.filter_by(id=event_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not row:
        return _error("Событие не найдено.", 404)
    data = _body()
    conflict = _expected_revision(row, data)
    if conflict:
        return conflict
    try:
        zone = _valid_tz(data.get("timezone", row.timezone_name))
        if "calendar_id" in data:
            calendar_row = _calendar_owned(int(data["calendar_id"]))
            if not calendar_row:
                return _error("Календарь не найден.", 404)
            row.calendar_id = calendar_row.id
        if "title" in data:
            row.title = str(data["title"]).strip()
            if not row.title or len(row.title) > 200:
                return _error("Некорректное название.")
        for field in ("description", "private_note"):
            if field in data:
                setattr(row, field, str(data[field])[:10000] or None)
        if row.temporal_kind == "all_day":
            row.starts_on = date.fromisoformat(data.get("start_date", row.starts_on.isoformat()))
            row.ends_on = date.fromisoformat(data.get("end_date", row.ends_on.isoformat()))
            if row.ends_on <= row.starts_on:
                raise ValueError("end_date must be after start_date (exclusive)")
        else:
            row.starts_at = _parse_instant(data["start_local"], zone, data.get("start_fold")) if "start_local" in data else row.starts_at
            if row.temporal_kind == "interval":
                row.ends_at = _parse_instant(data["end_local"], zone, data.get("end_fold")) if "end_local" in data else row.ends_at
                if row.ends_at <= row.starts_at:
                    raise ValueError("end must be after start")
        if data.get("blocks_availability"):
            return _error("Блокирование записи пока отключено.", 409)
        if "color_token" in data:
            row.color_token = str(data["color_token"])[:32]
        row.timezone_name = zone
        row.revision += 1
        row.updated_at = utc_now()
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    result = _commit()
    if result:
        return result
    _sync_source_reminders("personal_event", row.id)
    return jsonify({"success": True, "item": _event_json(row)})


@timespace_bp.post("/events/<int:event_id>/duplicate")
def duplicate_event(event_id):
    source = PersonalEvent.query.filter_by(id=event_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not source:
        return _error("Событие не найдено.", 404)
    data = request.get_json(silent=True) or {}
    new_starts_at, new_ends_at = source.starts_at, source.ends_at
    new_starts_on, new_ends_on = source.starts_on, source.ends_on
    try:
        zone_name = _valid_tz(data.get("timezone", source.timezone_name))
        if source.temporal_kind == "all_day":
            if data.get("target_date"):
                target_d = date.fromisoformat(str(data["target_date"]))
                span = (source.ends_on - source.starts_on) if (source.starts_on and source.ends_on) else timedelta(days=1)
                new_starts_on = target_d
                new_ends_on = target_d + span
            elif data.get("offset_days") is not None:
                shift = timedelta(days=int(data["offset_days"]))
                new_starts_on = source.starts_on + shift
                new_ends_on = source.ends_on + shift
        else:
            if data.get("start_local"):
                new_starts_at = _parse_instant(data["start_local"], zone_name, data.get("start_fold"))
                if data.get("end_local"):
                    new_ends_at = _parse_instant(data["end_local"], zone_name, data.get("end_fold"))
                elif source.ends_at and source.starts_at:
                    new_ends_at = new_starts_at + (source.ends_at - source.starts_at)
            elif data.get("target_date") and source.starts_at:
                target_d = date.fromisoformat(str(data["target_date"]))
                z = ZoneInfo(zone_name)
                loc_start = source.starts_at.astimezone(z)
                new_starts_at = parse_local_to_utc(target_d.isoformat(), loc_start.time().isoformat(timespec="minutes"), zone_name, ambiguous_policy="earlier")
                if source.ends_at:
                    new_ends_at = new_starts_at + (source.ends_at - source.starts_at)
            elif data.get("offset_days") is not None and source.starts_at:
                days = int(data["offset_days"])
                z = ZoneInfo(zone_name)
                loc_start = source.starts_at.astimezone(z)
                target_d = loc_start.date() + timedelta(days=days)
                new_starts_at = parse_local_to_utc(target_d.isoformat(), loc_start.time().isoformat(timespec="minutes"), zone_name, ambiguous_policy="earlier")
                if source.ends_at:
                    new_ends_at = new_starts_at + (source.ends_at - source.starts_at)
    except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))

    row = PersonalEvent(owner_user_id=_owner_id(), calendar_id=source.calendar_id, title=source.title,
                        description=source.description, private_note=source.private_note, temporal_kind=source.temporal_kind,
                        starts_at=new_starts_at, ends_at=new_ends_at, starts_on=new_starts_on, ends_on=new_ends_on,
                        timezone_name=source.timezone_name, color_token=source.color_token, blocks_availability=False)
    db.session.add(row)
    result = _commit()
    if result:
        return result
    return jsonify({"success": True, "item": _event_json(row)}), 201


@timespace_bp.delete("/events/<int:event_id>")
def delete_event(event_id):
    row = PersonalEvent.query.filter_by(id=event_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not row:
        return _error("Событие не найдено.", 404)
    row.deleted_at = utc_now()
    row.revision += 1
    result = _commit()
    if result:
        return result
    _sync_source_reminders("personal_event", row.id)
    return jsonify({"success": True})


@timespace_bp.post("/series")
def create_series():
    data = _body()
    try:
        idempotency_key = _idempotency_key(data)
    except ValueError as exc:
        return _error(str(exc))
    existing = _idempotent_existing(PersonalEventSeries, idempotency_key)
    if existing:
        return jsonify({"success": True, "series_id": existing.id, "revision": existing.revision, "idempotent_replay": True}), 200
    title = str(data.get("title", "")).strip()
    if not title or len(title) > 200:
        return _error("Название серии обязательно.")
    try:
        zone = _valid_tz(data.get("timezone"))
        start_day = date.fromisoformat(data["start_date"])
        rule = validate_recurrence(data.get("recurrence", {}), start_day)
        calendar_row = _calendar_owned(int(data["calendar_id"])) if data.get("calendar_id") else _default_calendar()
        if not calendar_row:
            return _error("Календарь не найден.", 404)
        all_day = bool(data.get("all_day"))
        if all_day:
            duration = int(data.get("all_day_days", 1))
            if duration < 1 or duration > 31:
                raise ValueError("all_day_days must be between 1 and 31")
            local_time = None
            duration_min = None
            fold_policy = 0
        else:
            local_time = time.fromisoformat(data["local_time"])
            duration_min = int(data.get("duration_minutes", 60))
            duration = None
            fold_policy = int(data.get("fold_policy", 0))
            if fold_policy not in (0, 1):
                raise ValueError("fold_policy must be 0 or 1")
            if duration_min < 1 or duration_min > 1440:
                raise ValueError("duration_minutes must be between 1 and 1440")
            # A recurring candidate in a DST gap is skipped by the recurrence engine.
        if data.get("blocks_availability"):
            return _error("Блокирование записи для серий пока отключено.", 409)
        row = PersonalEventSeries(owner_user_id=_owner_id(), calendar_id=calendar_row.id, title=title,
                                  description=str(data.get("description", ""))[:10000] or None,
                                  private_note=str(data.get("private_note", ""))[:10000] or None,
                                  timezone_name=zone, starts_on=start_day, starts_local_time=local_time,
                                  occurrence_key_time=local_time, fold_policy=fold_policy,
                                  duration_minutes=duration_min, all_day_days=duration,
                                  recurrence=rule, color_token=data.get("color_token"), blocks_availability=False)
        row.idempotency_key = idempotency_key
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    db.session.add(row)
    result = _commit()
    if result:
        existing = _idempotent_existing(PersonalEventSeries, idempotency_key)
        if existing:
            return jsonify({"success": True, "series_id": existing.id, "revision": existing.revision, "idempotent_replay": True}), 200
        return result
    return jsonify({"success": True, "series_id": row.id, "revision": row.revision}), 201


@timespace_bp.post("/series/<int:series_id>/exceptions")
def update_series_occurrence(series_id):
    series = PersonalEventSeries.query.filter_by(id=series_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not series:
        return _error("Серия не найдена.", 404)
    data = _body()
    key = str(data.get("occurrence_key", ""))
    try:
        key_day = date.fromisoformat(key.split("T", 1)[0])
        key_time = series.occurrence_key_time or series.starts_local_time
        if key != occurrence_key(key_day, key_time):
            raise ValueError("occurrence_key does not match the original series instance")
        if not occurrence_is_generated(series, key_day):
            raise ValueError("occurrence_key is not an instance generated by this series")
    except ValueError as exc:
        return _error(str(exc))
    action = data.get("action", "update")
    scope = data.get("scope", "this")
    existing = PersonalEventException.query.filter_by(series_id=series.id, owner_user_id=_owner_id(), occurrence_key=key).first()
    if existing and existing.canceled and action == "cancel":
        return jsonify({"success": True, "series_revision": series.revision})
    if existing and action in {"update", "move", "cancel"}:
        try:
            if data.get("exception_revision") is None or int(data["exception_revision"]) != existing.revision:
                return _error("Экземпляр серии изменился в другой вкладке.", 409)
        except (TypeError, ValueError):
            return _error("exception_revision must be an integer")
    if action == "cancel":
        exception = existing or PersonalEventException(series_id=series.id, owner_user_id=_owner_id(), occurrence_key=key)
        if existing:
            exception.revision += 1
        exception.canceled = True
        exception.override = {}
        db.session.add(exception)
    elif action in {"update", "move"} and scope == "this":
        exception = existing or PersonalEventException(series_id=series.id, owner_user_id=_owner_id(), occurrence_key=key)
        override = dict(exception.override or {})
        for field in ("title", "description", "private_note", "color_token"):
            if field in data:
                override[field] = str(data[field])[:10000]
        if series.starts_local_time and ("start_local" in data or "duration_minutes" in data):
            zone = _valid_tz(data.get("timezone", series.timezone_name))
            old_start = _parse_instant(f"{key_day.isoformat()}T{series.starts_local_time.isoformat(timespec='minutes')}", series.timezone_name, series.fold_policy)
            start = _parse_instant(data.get("start_local", old_start.astimezone(ZoneInfo(zone)).replace(tzinfo=None).isoformat(timespec="minutes")), zone, data.get("fold", series.fold_policy))
            duration = int(data.get("duration_minutes", series.duration_minutes))
            if duration < 1 or duration > 1440:
                raise ValueError("duration_minutes must be between 1 and 1440")
            override["starts_at"] = format_utc_iso_z(start)
            override["ends_at"] = format_utc_iso_z(start + timedelta(minutes=duration))
            override["timezone"] = zone
        elif not series.starts_local_time and ("start_date" in data or "end_date" in data):
            moved_start = date.fromisoformat(data.get("start_date", key_day.isoformat()))
            moved_end = date.fromisoformat(data.get("end_date", (moved_start + timedelta(days=int(series.all_day_days or 1))).isoformat()))
            if moved_end <= moved_start:
                raise ValueError("end_date must be after start_date (exclusive)")
            override["start_date"] = moved_start.isoformat()
            override["end_date"] = moved_end.isoformat()
        exception.canceled = False
        exception.override = override
        exception.revision = (exception.revision or 0) + 1
        db.session.add(exception)
    elif scope == "all" and action == "update":
        if data.get("series_revision") is None or str(data["series_revision"]).isdigit() is False or int(data["series_revision"]) != series.revision:
            return _error("Серия изменилась в другой вкладке.", 409)
        for field in ("title", "description", "private_note", "color_token"):
            if field in data:
                setattr(series, field, str(data[field])[:10000] or None)
        if "recurrence" in data:
            new_rule = validate_recurrence(data["recurrence"], series.starts_on)
            for exception in PersonalEventException.query.filter_by(series_id=series.id, owner_user_id=_owner_id()).all():
                day = date.fromisoformat(exception.occurrence_key.split("T", 1)[0])
                class _RuleView:
                    pass
                candidate = _RuleView()
                candidate.recurrence = new_rule
                candidate.starts_on = series.starts_on
                candidate.starts_local_time = series.starts_local_time
                candidate.timezone_name = series.timezone_name
                if not occurrence_is_generated(candidate, day):
                    return _error("Новое правило сделает сохранённое исключение недействительным. Сначала разрешите конфликт исключения.", 409)
            series.recurrence = new_rule
        if "local_time" in data and series.starts_local_time:
            series.starts_local_time = time.fromisoformat(data["local_time"])
        if "fold_policy" in data:
            fold_policy = int(data["fold_policy"])
            if fold_policy not in (0, 1):
                return _error("fold_policy must be 0 or 1")
            series.fold_policy = fold_policy
        if "timezone" in data:
            series.timezone_name = _valid_tz(data["timezone"])
        if "duration_minutes" in data and series.starts_local_time:
            duration = int(data["duration_minutes"])
            if duration < 1 or duration > 1440:
                return _error("duration_minutes must be between 1 and 1440")
            series.duration_minutes = duration
        series.revision += 1
    elif scope == "future" and action == "update":
        if data.get("series_revision") is None or str(data["series_revision"]).isdigit() is False or int(data["series_revision"]) != series.revision:
            return _error("Серия изменилась в другой вкладке.", 409)
        # Split at the original local occurrence date; old history and exceptions remain.
        old_rule = dict(series.recurrence or {})
        previous_count = count_actual_occurrences(series, key_day)
        old_rule["until"] = (key_day - timedelta(days=1)).isoformat()
        if old_rule.get("count") is not None:
            old_rule["count"] = previous_count
        new_rule = validate_recurrence(data.get("recurrence", series.recurrence), key_day)
        new_local_time = time.fromisoformat(data["local_time"]) if data.get("local_time") else series.starts_local_time
        new_duration = int(data.get("duration_minutes", series.duration_minutes or 0)) if new_local_time else None
        if new_local_time and (new_duration is None or new_duration < 1 or new_duration > 1440):
            return _error("duration_minutes must be between 1 and 1440")
        if "recurrence" not in data and new_rule.get("count") is not None:
            new_rule["count"] = max(1, int(new_rule["count"]) - previous_count)
        new_timezone = _valid_tz(data.get("timezone", series.timezone_name))
        new_fold = int(data.get("fold_policy", series.fold_policy))
        if new_fold not in (0, 1):
            return _error("fold_policy must be 0 or 1")
        if previous_count == 0:
            series.deleted_at = utc_now()
        new_row = PersonalEventSeries(owner_user_id=_owner_id(), calendar_id=series.calendar_id,
                                      title=str(data.get("title", series.title))[:200],
                                      description=data.get("description", series.description),
                                      private_note=data.get("private_note", series.private_note),
                                      timezone_name=new_timezone, starts_on=key_day,
                                      starts_local_time=new_local_time,
                                      occurrence_key_time=key_time, fold_policy=new_fold,
                                      duration_minutes=new_duration, all_day_days=series.all_day_days if not new_local_time else None,
                                      recurrence=new_rule, color_token=data.get("color_token", series.color_token),
                                      blocks_availability=series.blocks_availability, status=series.status)
        db.session.add(new_row)
        series.recurrence = old_rule
        series.revision += 1
        db.session.flush()
        # Preserve future individual overrides and their original occurrence keys.
        for exception in PersonalEventException.query.filter_by(series_id=series.id, owner_user_id=_owner_id()).all():
            if exception.occurrence_key.split("T", 1)[0] >= key_day.isoformat():
                exception.series_id = new_row.id
                exception.revision += 1
    else:
        return _error("Unsupported occurrence operation or scope")
    result = _commit()
    if result:
        return result
    _sync_source_reminders("personal_series", series.id)
    return jsonify({"success": True, "series_revision": series.revision})


@timespace_bp.get("/tasks")
def list_tasks():
    try:
        limit = max(1, min(int(request.args.get("limit", 200)), 200))
        offset = max(0, int(request.args.get("offset", 0)))
    except (TypeError, ValueError):
        return _error("limit and offset must be integers")
    if offset > 5000:
        return _error("Task offset cannot exceed 5000; narrow the task view")
    query = PersonalTask.query.filter_by(owner_user_id=_owner_id(), deleted_at=None)
    if request.args.get("inbox") == "1":
        query = query.filter(PersonalTask.planned_on.is_(None), PersonalTask.status == "active")
    rows = query.order_by(PersonalTask.planned_on.is_(None).desc(), PersonalTask.planned_on, PersonalTask.id).limit(limit + offset + 1).all()
    truncated = len(rows) == limit + offset + 1
    items = rows[offset:offset + limit]
    next_offset = offset + len(items) if truncated and items and offset + len(items) <= 5000 else None
    return jsonify({"success": True, "items": [_task_json(row) for row in items], "pagination": {
        "limit": limit, "offset": offset, "returned": len(items), "truncated": truncated,
        "next_offset": next_offset, "cap_reached": bool(truncated and next_offset is None),
    }})


@timespace_bp.post("/tasks")
def create_task():
    data = _body()
    try:
        idempotency_key = _idempotency_key(data)
    except ValueError as exc:
        return _error(str(exc))
    existing = _idempotent_existing(PersonalTask, idempotency_key)
    if existing:
        return jsonify({"success": True, "item": _task_json(existing), "idempotent_replay": True}), 200
    title = str(data.get("title", "")).strip()
    if not title or len(title) > 200:
        return _error("Название задачи обязательно.")
    try:
        zone = _valid_tz(data.get("timezone"))
        calendar_row = _calendar_owned(int(data["calendar_id"])) if data.get("calendar_id") else _default_calendar()
        if data.get("calendar_id") and not calendar_row:
            return _error("Календарь не найден.", 404)
        checklist = data.get("checklist", [])
        if not isinstance(checklist, list) or len(checklist) > 100:
            raise ValueError("checklist must be a list of up to 100 items")
        normalized = []
        for item in checklist:
            if isinstance(item, str):
                label, done = item, False
            elif isinstance(item, dict):
                label, done = str(item.get("text", "")), bool(item.get("done", False))
            else:
                raise ValueError("invalid checklist item")
            if not label.strip() or len(label) > 300:
                raise ValueError("checklist item text must contain 1 to 300 characters")
            normalized.append({"text": label.strip(), "done": done})
        row = PersonalTask(owner_user_id=_owner_id(), calendar_id=calendar_row.id if calendar_row else None,
                           title=title, description=str(data.get("description", ""))[:10000] or None,
                           checklist=normalized, priority=data.get("priority", "normal"),
                           planned_on=date.fromisoformat(data["planned_on"]) if data.get("planned_on") else None,
                           deadline_at=_parse_instant(data["deadline_local"], zone, data.get("deadline_fold")) if data.get("deadline_local") else None,
                           timezone_name=zone)
        row.idempotency_key = idempotency_key
        if row.priority not in {"low", "normal", "high"}:
            raise ValueError("priority must be low, normal or high")
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    db.session.add(row)
    result = _commit()
    if result:
        existing = _idempotent_existing(PersonalTask, idempotency_key)
        if existing:
            return jsonify({"success": True, "item": _task_json(existing), "idempotent_replay": True}), 200
        return result
    return jsonify({"success": True, "item": _task_json(row)}), 201


@timespace_bp.patch("/tasks/<int:task_id>")
def update_task(task_id):
    row = PersonalTask.query.filter_by(id=task_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not row:
        return _error("Задача не найдена.", 404)
    data = _body()
    conflict = _expected_revision(row, data)
    if conflict:
        return conflict
    try:
        if "title" in data:
            row.title = str(data["title"]).strip()
            if not row.title or len(row.title) > 200:
                raise ValueError("Некорректное название")
        if "description" in data:
            row.description = str(data["description"])[:10000] or None
        if "checklist" in data:
            items = data["checklist"]
            if not isinstance(items, list) or len(items) > 100:
                raise ValueError("checklist must be a list of up to 100 items")
            row.checklist = [{"text": str(i["text"]).strip()[:300], "done": bool(i.get("done"))} for i in items if isinstance(i, dict) and str(i.get("text", "")).strip()]
        if "planned_on" in data:
            row.planned_on = date.fromisoformat(data["planned_on"]) if data["planned_on"] else None
        if "priority" in data:
            if data["priority"] not in {"low", "normal", "high"}:
                raise ValueError("priority must be low, normal or high")
            row.priority = data["priority"]
        if "status" in data:
            if data["status"] not in {"active", "completed", "archived"}:
                raise ValueError("invalid task status")
            row.status = data["status"]
            row.completed_at = utc_now() if row.status == "completed" else None
            row.archived_at = utc_now() if row.status == "archived" else None
        row.revision += 1
        row.updated_at = utc_now()
    except (TypeError, ValueError) as exc:
        return _error(str(exc))
    result = _commit()
    if result:
        return result
    _sync_source_reminders("personal_task", row.id)
    return jsonify({"success": True, "item": _task_json(row)})


@timespace_bp.post("/tasks/<int:task_id>/blocks")
def create_task_block(task_id):
    task = PersonalTask.query.filter_by(id=task_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not task:
        return _error("Задача не найдена.", 404)
    data = _body()
    try:
        idempotency_key = _idempotency_key(data)
    except ValueError as exc:
        return _error(str(exc))
    existing = _idempotent_existing(PlannedTaskBlock, idempotency_key)
    if existing:
        return jsonify({"success": True, "id": existing.id, "task_id": existing.task_id, "revision": existing.revision, "idempotent_replay": True}), 200
    try:
        zone = _valid_tz(data.get("timezone", task.timezone_name))
        start = _parse_instant(data.get("start_local"), zone, data.get("start_fold"))
        end = _parse_instant(data.get("end_local"), zone, data.get("end_fold"))
        if end <= start:
            raise ValueError("end must be after start")
        block = PlannedTaskBlock(owner_user_id=_owner_id(), task_id=task.id, starts_at=start, ends_at=end, timezone_name=zone, idempotency_key=idempotency_key)
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    db.session.add(block)
    result = _commit()
    if result:
        existing = _idempotent_existing(PlannedTaskBlock, idempotency_key)
        if existing:
            return jsonify({"success": True, "id": existing.id, "task_id": existing.task_id, "revision": existing.revision, "idempotent_replay": True}), 200
        return result
    return jsonify({"success": True, "id": block.id, "task_id": task.id, "revision": block.revision}), 201


@timespace_bp.patch("/blocks/<int:block_id>")
def update_task_block(block_id):
    row = PlannedTaskBlock.query.filter_by(id=block_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not row:
        return _error("Временной блок не найден.", 404)
    data = _body()
    conflict = _expected_revision(row, data)
    if conflict:
        return conflict
    try:
        zone = _valid_tz(data.get("timezone", row.timezone_name))
        start = _parse_instant(data.get("start_local"), zone, data.get("start_fold")) if "start_local" in data else row.starts_at
        end = _parse_instant(data.get("end_local"), zone, data.get("end_fold")) if "end_local" in data else row.ends_at
        if end <= start:
            raise ValueError("end must be after start")
        row.starts_at, row.ends_at, row.timezone_name = start, end, zone
        row.revision += 1
    except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    result = _commit()
    if result:
        return result
    _sync_source_reminders("planned_task_block", row.id)
    return jsonify({"success": True, "revision": row.revision})


@timespace_bp.post("/study-sessions")
def create_study_session():
    data = _body()
    try:
        idempotency_key = _idempotency_key(data)
    except ValueError as exc:
        return _error(str(exc))
    existing = _idempotent_existing(StudySession, idempotency_key)
    if existing:
        return jsonify({"success": True, "id": existing.id, "revision": existing.revision, "idempotent_replay": True}), 200
    title = str(data.get("title", "")).strip()
    if not title or len(title) > 200:
        return _error("Название учебной сессии обязательно.")
    try:
        zone = _valid_tz(data.get("timezone"))
        calendar_row = _calendar_owned(int(data["calendar_id"])) if data.get("calendar_id") else _default_calendar()
        if not calendar_row:
            return _error("Календарь не найден.", 404)
        start = _parse_instant(data.get("start_local"), zone, data.get("start_fold"))
        end = _parse_instant(data.get("end_local"), zone, data.get("end_fold"))
        if end <= start:
            raise ValueError("end must be after start")
        task_id = int(data["task_id"]) if data.get("task_id") else None
        if task_id and not PersonalTask.query.filter_by(id=task_id, owner_user_id=_owner_id(), deleted_at=None).first():
            return _error("Задача не найдена.", 404)
        source_type = data.get("source_type")
        source_id = int(data["source_id"]) if data.get("source_id") else None
        if source_type or source_id:
            if source_type != "submission" or not source_id:
                raise ValueError("Only an owned assignment submission may be linked")
            student = Student.query.filter_by(user_id=_owner_id()).first()
            submission = Submission.query.filter_by(submission_id=source_id, student_id=student.student_id if student else None).first()
            if not submission:
                return _error("Учебная работа не найдена или недоступна.", 404)
            assignment = Assignment.query.filter_by(assignment_id=submission.assignment_id, is_active=True).first()
            if not assignment:
                return _error("Учебная работа недоступна.", 404)
        row = StudySession(owner_user_id=_owner_id(), calendar_id=calendar_row.id, task_id=task_id,
                           source_type=source_type, source_id=source_id, title=title,
                           goal=str(data.get("goal", ""))[:5000] or None,
                           starts_at=start, ends_at=end, timezone_name=zone)
        row.idempotency_key = idempotency_key
    except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as exc:
        return _error(str(exc))
    db.session.add(row)
    result = _commit()
    if result:
        existing = _idempotent_existing(StudySession, idempotency_key)
        if existing:
            return jsonify({"success": True, "id": existing.id, "revision": existing.revision, "idempotent_replay": True}), 200
        return result
    return jsonify({"success": True, "id": row.id, "revision": row.revision}), 201


@timespace_bp.patch("/study-sessions/<int:session_id>")
def update_study_session(session_id):
    row = StudySession.query.filter_by(id=session_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not row:
        return _error("Учебная сессия не найдена.", 404)
    data = _body()
    conflict = _expected_revision(row, data)
    if conflict:
        return conflict
    if "title" in data:
        row.title = str(data["title"]).strip()
        if not row.title or len(row.title) > 200:
            return _error("Некорректное название")
    if "goal" in data:
        row.goal = str(data["goal"])[:5000] or None
    if "start_local" in data or "end_local" in data:
        try:
            zone = _valid_tz(data.get("timezone", row.timezone_name))
            start = _parse_instant(data["start_local"], zone, data.get("start_fold")) if "start_local" in data else row.starts_at
            end = _parse_instant(data["end_local"], zone, data.get("end_fold")) if "end_local" in data else row.ends_at
            if end <= start:
                raise ValueError("end must be after start")
            row.starts_at, row.ends_at, row.timezone_name = start, end, zone
        except (TypeError, ValueError, ZoneInfoNotFoundError) as exc:
            return _error(str(exc))
    if "status" in data:
        if data["status"] not in {"planned", "completed", "cancelled"}:
            return _error("invalid study session status")
        row.status = data["status"]
        row.completed_at = utc_now() if row.status == "completed" else None
    row.revision += 1
    result = _commit()
    if result:
        return result
    _sync_source_reminders("study_session", row.id)
    return jsonify({"success": True, "revision": row.revision})


@timespace_bp.delete("/<kind>/<int:item_id>")
def soft_delete(kind, item_id):
    models = {"event": PersonalEvent, "task": PersonalTask, "block": PlannedTaskBlock, "study-session": StudySession, "series": PersonalEventSeries}
    reminder_targets = {"event": "personal_event", "task": "personal_task", "block": "planned_task_block", "study-session": "study_session", "series": "personal_series"}
    model = models.get(kind)
    if not model:
        return _error("unsupported object type")
    row = model.query.filter_by(id=item_id, owner_user_id=_owner_id(), deleted_at=None).first()
    if not row:
        return _error("Объект не найден.", 404)
    now = utc_now()
    row.deleted_at = now
    if hasattr(row, "revision"):
        row.revision += 1
    if kind == "task":
        PlannedTaskBlock.query.filter_by(task_id=row.id, owner_user_id=_owner_id(), deleted_at=None).update(
            {"deleted_at": now}, synchronize_session=False
        )
    result = _commit()
    if result:
        return result
    _sync_source_reminders(reminder_targets[kind], row.id)
    return jsonify({"success": True})


@timespace_bp.get("/trash")
def list_trash():
    owner = _owner_id()
    items = []
    for kind, model in (("event", PersonalEvent), ("series", PersonalEventSeries), ("task", PersonalTask), ("block", PlannedTaskBlock), ("study-session", StudySession)):
        rows = model.query.filter_by(owner_user_id=owner).filter(model.deleted_at.isnot(None)).order_by(model.deleted_at.desc()).limit(100).all()
        items.extend({"kind": kind, "id": row.id, "title": getattr(row, "title", kind), "deleted_at": row.deleted_at.isoformat()} for row in rows)
    return jsonify({"success": True, "items": sorted(items, key=lambda item: item["deleted_at"], reverse=True)[:200]})


@timespace_bp.post("/<kind>/<int:item_id>/restore")
def restore(kind, item_id):
    models = {"event": PersonalEvent, "series": PersonalEventSeries, "task": PersonalTask, "block": PlannedTaskBlock, "study-session": StudySession}
    reminder_targets = {"event": "personal_event", "task": "personal_task", "block": "planned_task_block", "study-session": "study_session", "series": "personal_series"}
    model = models.get(kind)
    if not model:
        return _error("unsupported object type")
    row = model.query.filter_by(id=item_id, owner_user_id=_owner_id()).filter(model.deleted_at.isnot(None)).first()
    if not row:
        return _error("Удалённый объект не найден.", 404)
    if hasattr(row, "calendar_id") and row.calendar_id:
        calendar_row = _calendar_owned(row.calendar_id, active=False)
        if not calendar_row or calendar_row.archived_at:
            return _error("Восстановите календарь перед восстановлением объекта.", 409)
    old_deleted_at = row.deleted_at
    row.deleted_at = None
    if hasattr(row, "revision"):
        row.revision += 1
    if kind == "task" and old_deleted_at:
        PlannedTaskBlock.query.filter(
            PlannedTaskBlock.task_id == row.id,
            PlannedTaskBlock.owner_user_id == _owner_id(),
            PlannedTaskBlock.deleted_at >= old_deleted_at - timedelta(seconds=2),
            PlannedTaskBlock.deleted_at <= old_deleted_at + timedelta(seconds=2),
        ).update({"deleted_at": None}, synchronize_session=False)
    result = _commit()
    if result:
        return result
    _sync_source_reminders(reminder_targets[kind], row.id)
    return jsonify({"success": True})
