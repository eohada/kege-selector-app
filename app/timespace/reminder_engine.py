"""PostgreSQL-backed scheduling, outbox replanning and in-app delivery."""
from __future__ import annotations

import hashlib
import html
import logging
import uuid
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_

logger = logging.getLogger(__name__)

from app.models import (
    ReminderDelivery,
    ReminderOutbox,
    ReminderSchedule,
    TimeSpaceReminderPreference,
    User,
    UserNotification,
    db,
)
from app.timespace.recurrence import count_actual_occurrences, matches_occurrence, occurrence_key, validate_recurrence
from app.timespace.reminder_sources import SourceOccurrence, resolve_target
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import UTC, utc_now


HORIZON = timedelta(days=45)
RECONCILE_EARLY_BY = timedelta(days=10)
ORDINARY_GRACE = timedelta(hours=24)
POINT_IN_TIME_GRACE = timedelta(minutes=5)
CLAIM_LEASE = timedelta(minutes=2)
MAX_SOURCE_SCAN_DAYS = 20000
MAX_BATCH = 100


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def enqueue_outbox(*, event_type: str, target_type: str, target_id: int | None = None,
                   owner_user_id: int | None = None, schedule_id: str | None = None) -> ReminderOutbox:
    row = ReminderOutbox(
        outbox_id=str(uuid.uuid4()), event_type=event_type, target_type=target_type,
        target_id=target_id, owner_user_id=owner_user_id, schedule_id=schedule_id,
        status="pending", available_at=utc_now(), created_at=utc_now(),
    )
    db.session.add(row)
    return row


def _preference(owner_user_id: int, *, lock: bool = False) -> TimeSpaceReminderPreference:
    query = TimeSpaceReminderPreference.query.filter_by(owner_user_id=owner_user_id)
    row = query.with_for_update().first() if lock else query.first()
    if row:
        return row
    owner = db.session.get(User, owner_user_id)
    timezone_name = effective_timezone_name(owner)
    return TimeSpaceReminderPreference(owner_user_id=owner_user_id, in_app_enabled=True,
                                       quiet_hours_enabled=False, timezone_name=timezone_name)


def _inside_quiet(due_at: datetime, preference: TimeSpaceReminderPreference) -> datetime:
    if not preference.quiet_hours_enabled or not preference.quiet_start or not preference.quiet_end:
        return due_at
    zone = ZoneInfo(preference.timezone_name)
    local = due_at.astimezone(zone)
    start, end = preference.quiet_start, preference.quiet_end
    local_time = local.timetz().replace(tzinfo=None)
    if start < end:
        quiet = start <= local_time < end
        end_day = local.date()
    else:
        quiet = local_time >= start or local_time < end
        end_day = local.date() + (timedelta(days=1) if local_time >= start else timedelta())
    if not quiet:
        return due_at
    wall = datetime.combine(end_day, end)
    # Quiet-hours boundaries are recurring wall-clock times. If a timezone gap
    # occurs at the boundary, the first real minute after it is selected.
    for minute in range(181):
        candidate_wall = wall + timedelta(minutes=minute)
        for fold in (0, 1):
            candidate = candidate_wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
            if candidate.astimezone(zone).replace(tzinfo=None) == candidate_wall:
                return candidate
    raise ValueError("quiet-hour boundary could not be resolved")


def _source_is_stale(schedule: ReminderSchedule, occurrence: SourceOccurrence, now: datetime, due_at: datetime) -> str | None:
    if not schedule.is_active or schedule.deleted_at:
        return "cancelled"
    if occurrence.source_status.strip().upper() in {"SUBMITTED", "GRADED", "COMPLETED", "CANCELLED", "CANCELED", "EXPIRED"}:
        return "skipped"
    if schedule.rule_kind == "relative" and schedule.relative_anchor == "start" and occurrence.starts_at:
        offset = int(schedule.offset_seconds or 0)
        if offset < 0 and occurrence.starts_at <= now:
            return "skipped"
        if offset == 0 and now > occurrence.starts_at + POINT_IN_TIME_GRACE:
            return "skipped"
    if schedule.rule_kind == "relative" and schedule.relative_anchor == "deadline":
        deadline = occurrence.deadline_at
        if deadline:
            if due_at < deadline and deadline <= now:
                return "skipped"
            if due_at >= deadline and now > due_at + POINT_IN_TIME_GRACE:
                return "skipped"
    if schedule.target_type == "homework_deadline" and occurrence.deadline_at:
        deadline = _as_utc(occurrence.deadline_at)
        if due_at < deadline <= now:
            return "skipped"
        if due_at >= deadline and now > due_at + POINT_IN_TIME_GRACE:
            return "skipped"
    if occurrence.valid_until and occurrence.valid_until <= now and schedule.rule_kind == "relative":
        return "skipped"
    if due_at < now - ORDINARY_GRACE:
        return "expired"
    return None


def _due_for(schedule: ReminderSchedule, occurrence: SourceOccurrence, key: str | None = None) -> datetime | None:
    if schedule.rule_kind == "absolute":
        if schedule.target_type == "standalone" and schedule.repeat_rule:
            zone = ZoneInfo(schedule.timezone_name)
            initial = _as_utc(schedule.absolute_at).astimezone(zone)
            try:
                day = date.fromisoformat((key or "").split("T", 1)[0])
            except ValueError:
                return None
            return _wall_time(day, initial.timetz().replace(tzinfo=None), zone.key)
        return _as_utc(schedule.absolute_at)
    if schedule.relative_anchor == "date":
        if occurrence.local_date is None or schedule.local_time is None:
            return None
        due_date = occurrence.local_date + timedelta(days=int(schedule.day_offset or 0))
        return _wall_time(due_date, schedule.local_time, occurrence.timezone_name)
    anchor = occurrence.starts_at if schedule.relative_anchor == "start" else occurrence.deadline_at
    if anchor is None:
        return None
    return _as_utc(anchor) + timedelta(seconds=int(schedule.offset_seconds or 0))


def _wall_time(day: date, wall_time: time, timezone_name: str) -> datetime | None:
    zone = ZoneInfo(timezone_name)
    wall = datetime.combine(day, wall_time.replace(tzinfo=None))
    values = []
    for fold in (0, 1):
        value = wall.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if value.astimezone(zone).replace(tzinfo=None) == wall and value not in values:
            values.append(value)
    return min(values) if values else None


def _standalone_repeats(schedule: ReminderSchedule, now: datetime, horizon_end: datetime) -> list[tuple[str, datetime, SourceOccurrence]]:
    zone = ZoneInfo(schedule.timezone_name)
    initial = _as_utc(schedule.absolute_at).astimezone(zone)
    start_day = initial.date()
    rule = validate_recurrence(schedule.repeat_rule, start_day)
    template = SimpleNamespace(
        starts_on=start_day,
        starts_local_time=initial.timetz().replace(tzinfo=None),
        timezone_name=schedule.timezone_name,
        fold_policy=0,
        recurrence=rule,
    )
    local_from = max(start_day, (now - ORDINARY_GRACE).astimezone(zone).date() - timedelta(days=1))
    local_to = horizon_end.astimezone(zone).date() + timedelta(days=2)
    previous_count = count_actual_occurrences(template, local_from) if rule.get("count") and local_from > start_day else 0
    results = []
    cursor = local_from
    examined = 0
    while cursor < local_to:
        examined += 1
        if examined > MAX_SOURCE_SCAN_DAYS:
            raise ValueError("standalone reminder recurrence scan exceeded its bounded range")
        if rule.get("until") and cursor > date.fromisoformat(rule["until"]):
            break
        if matches_occurrence(template, cursor):
            due = _wall_time(cursor, initial.timetz().replace(tzinfo=None), schedule.timezone_name)
            if due:
                previous_count += 1
                if rule.get("count") and previous_count > int(rule["count"]):
                    break
                if now - ORDINARY_GRACE <= due <= horizon_end:
                    key = occurrence_key(cursor, initial.timetz().replace(tzinfo=None))
                    results.append((key, due, SourceOccurrence(key, schedule.title or "Напоминание", schedule.timezone_name)))
        cursor += timedelta(days=1)
    return results


def _desired_deliveries(schedule: ReminderSchedule, now: datetime, horizon_end: datetime) -> tuple[bool, dict[str, tuple[datetime, datetime, SourceOccurrence]]]:
    if schedule.target_type == "standalone" and schedule.repeat_rule:
        contexts = _standalone_repeats(schedule, now, horizon_end)
        preference = _preference(schedule.owner_user_id)
        return True, {key: (due, _inside_quiet(due, preference), source) for key, due, source in contexts}
    occurrences = resolve_target(schedule, now=now, end_at=horizon_end, lock=True)
    if occurrences is None:
        return False, {}
    desired = {}
    preference = _preference(schedule.owner_user_id)
    for occurrence in occurrences:
        if schedule.applies_to == "single" and schedule.occurrence_key and occurrence.occurrence_key != schedule.occurrence_key:
            continue
        key = occurrence.occurrence_key if schedule.applies_to == "series" or schedule.occurrence_key else "single"
        due = _due_for(schedule, occurrence, key)
        if due is None:
            continue
        if schedule.rule_kind == "relative" and schedule.target_type == "personal_series" and not (now - ORDINARY_GRACE <= due <= horizon_end):
            continue
        if due < now - ORDINARY_GRACE:
            continue
        if schedule.target_type == "standalone" and schedule.repeat_rule is None and due > now + timedelta(days=3650):
            raise ValueError("standalone reminder may not be scheduled more than 10 years ahead")
        effective = _inside_quiet(due, preference)
        desired[key] = (due, effective, occurrence)
    return True, desired


def _cancel_open_deliveries(schedule_id: str, *, status: str = "cancelled", generation: int | None = None) -> int:
    query = ReminderDelivery.query.filter_by(schedule_id=schedule_id).filter(ReminderDelivery.status.in_(["pending", "claimed"]))
    if generation is not None:
        query = query.filter_by(generation=generation)
    rows = query.all()
    for row in rows:
        row.status = status
        row.claim_token = None
        row.claimed_until = None
    return len(rows)


def replan_schedule(schedule_id: str, *, now: datetime | None = None, force_generation: bool = False) -> int:
    now = _as_utc(now or utc_now())
    schedule = ReminderSchedule.query.filter_by(schedule_id=schedule_id).with_for_update().first()
    if not schedule:
        return 0
    if not schedule.is_active or schedule.deleted_at:
        _cancel_open_deliveries(schedule_id)
        return 0
    preference = _preference(schedule.owner_user_id, lock=True)
    if not preference.in_app_enabled:
        if _cancel_open_deliveries(schedule_id):
            schedule.generation += 1
            schedule.revision += 1
        schedule.materialized_until = max(_as_utc(schedule.materialized_until) if schedule.materialized_until else now, now + HORIZON)
        return 0

    horizon_end = max(now + HORIZON, _as_utc(schedule.materialized_until) if schedule.materialized_until else now)
    valid_target, desired = _desired_deliveries(schedule, now, horizon_end)
    if not valid_target:
        schedule.is_active = False
        schedule.generation += 1
        schedule.revision += 1
        _cancel_open_deliveries(schedule_id)
        return 0

    generation_rows = ReminderDelivery.query.filter(
        ReminderDelivery.schedule_id == schedule_id,
        ReminderDelivery.generation == schedule.generation,
    ).with_for_update().all()
    existing_by_key = {row.occurrence_key: row for row in generation_rows if row.status in {"pending", "claimed"}}
    history_keys = {
        row.occurrence_key for row in ReminderDelivery.query.filter(
            ReminderDelivery.schedule_id == schedule_id,
            ReminderDelivery.status.in_(["sent", "skipped", "expired"]),
        ).all()
    }
    known_keys = {row.occurrence_key for row in generation_rows} | history_keys
    mismatch = force_generation
    for key, row in existing_by_key.items():
        expected = desired.get(key)
        row_due = _as_utc(row.due_at)
        if expected is None:
            # Keep a previously materialized one-off outside the moving horizon.
            if not schedule.repeat_rule and row_due > horizon_end:
                desired[key] = (row_due, _as_utc(row.not_before), SourceOccurrence(key, schedule.title or "Напоминание", schedule.timezone_name))
                continue
            if row_due >= now - ORDINARY_GRACE:
                mismatch = True
            continue
        due, not_before, _source = expected
        if row_due != due or _as_utc(row.not_before) != not_before:
            mismatch = True
    if mismatch:
        old_generation = schedule.generation
        schedule.generation += 1
        schedule.revision += 1
        _cancel_open_deliveries(schedule_id, generation=old_generation)
        existing_by_key = {}
        known_keys = history_keys

    made = 0
    for key, (due, not_before, source) in desired.items():
        if key in existing_by_key or key in known_keys:
            continue
        disposition = _source_is_stale(schedule, source, now, due)
        status = disposition or "pending"
        if status in {"skipped", "expired", "cancelled"}:
            continue
        identity = f"{schedule.schedule_id}:{schedule.generation}:{key}:in_app"
        digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        db.session.add(ReminderDelivery(
            delivery_id=str(uuid.uuid4()), schedule_id=schedule.schedule_id,
            owner_user_id=schedule.owner_user_id, occurrence_key=key, channel="in_app",
            due_at=due, not_before=not_before, status="pending", generation=schedule.generation,
            idempotency_key=digest, created_at=now,
        ))
        made += 1
    schedule.materialized_until = horizon_end
    return made


def _schedules_for_outbox(row: ReminderOutbox):
    if row.schedule_id:
        return ReminderSchedule.query.filter_by(schedule_id=row.schedule_id).all()
    query = ReminderSchedule.query.filter_by(is_active=True, deleted_at=None)
    if row.target_type == "owner_preferences":
        return query.filter_by(owner_user_id=row.owner_user_id).all()
    return query.filter_by(target_type=row.target_type, target_id=row.target_id).all()


def process_outbox(*, now: datetime | None = None, limit: int = MAX_BATCH) -> dict[str, int]:
    now = _as_utc(now or utc_now())
    limit = max(1, min(int(limit), MAX_BATCH))
    dialect = db.engine.dialect.name
    query = ReminderOutbox.query.filter(
        or_(
            and_(ReminderOutbox.status == "pending", ReminderOutbox.available_at <= now),
            and_(ReminderOutbox.status == "claimed", ReminderOutbox.claimed_until <= now),
        ),
    ).order_by(ReminderOutbox.created_at, ReminderOutbox.outbox_id).with_for_update(skip_locked=dialect == "postgresql").limit(limit)
    rows = query.all()
    claimed = []
    for row in rows:
        row.status = "claimed"
        row.claimed_until = now + CLAIM_LEASE
        row.attempt_count += 1
        row.claim_token = str(uuid.uuid4())
        claimed.append((row.outbox_id, row.claim_token))
        row.last_error_code = None
    db.session.commit()

    result = {"claimed": len(claimed), "processed": 0, "retried": 0}
    for outbox_id, token in claimed:
        try:
            row = ReminderOutbox.query.filter_by(outbox_id=outbox_id, status="claimed", claim_token=token).with_for_update().first()
            if not row:
                db.session.rollback()
                continue
            force_generation = row.event_type in {"preferences_changed", "schedule_replaced"}
            schedules = _schedules_for_outbox(row)
            for schedule in schedules:
                replan_schedule(schedule.schedule_id, now=now, force_generation=force_generation)
            row.status = "processed"
            row.processed_at = now
            row.claim_token = None
            row.claimed_until = None
            row.last_error_code = None
            db.session.commit()
            result["processed"] += 1
        except Exception:
            db.session.rollback()
            retry = ReminderOutbox.query.filter_by(outbox_id=outbox_id).with_for_update().first()
            if retry:
                retry.status = "pending" if retry.attempt_count < 8 else "failed"
                retry.claim_token = None
                retry.claimed_until = None
                retry.available_at = now + timedelta(seconds=min(900, 2 ** min(retry.attempt_count, 9)))
                retry.last_error_code = "replan_failed"
                db.session.commit()
                result["retried"] += 1
    return result


def replenish_recurring_horizon(*, now: datetime | None = None, limit: int = MAX_BATCH) -> int:
    now = _as_utc(now or utc_now())
    rows = ReminderSchedule.query.filter(
        ReminderSchedule.is_active.is_(True), ReminderSchedule.deleted_at.is_(None),
        or_(ReminderSchedule.applies_to == "series", ReminderSchedule.repeat_rule.is_not(None)),
        or_(ReminderSchedule.materialized_until.is_(None), ReminderSchedule.materialized_until <= now + RECONCILE_EARLY_BY),
    ).order_by(ReminderSchedule.materialized_until.nullsfirst(), ReminderSchedule.schedule_id).with_for_update(skip_locked=db.engine.dialect.name == "postgresql").limit(max(1, min(limit, MAX_BATCH))).all()
    count = 0
    for schedule in rows:
        count += replan_schedule(schedule.schedule_id, now=now)
    db.session.commit()
    return count


def claim_due_deliveries(*, now: datetime | None = None, limit: int = MAX_BATCH) -> list[tuple[str, str]]:
    now = _as_utc(now or utc_now())
    limit = max(1, min(int(limit), MAX_BATCH))
    dialect = db.engine.dialect.name
    rows = ReminderDelivery.query.filter(
        or_(
            and_(ReminderDelivery.status == "pending", ReminderDelivery.not_before <= now),
            and_(ReminderDelivery.status == "claimed", ReminderDelivery.claimed_until <= now),
        ),
    ).order_by(ReminderDelivery.not_before, ReminderDelivery.delivery_id).with_for_update(skip_locked=dialect == "postgresql").limit(limit).all()
    claims = []
    for row in rows:
        token = str(uuid.uuid4())
        row.status = "claimed"
        row.claim_token = token
        row.claimed_until = now + CLAIM_LEASE
        row.attempt_count += 1
        claims.append((row.delivery_id, token))
    db.session.commit()
    return claims


def _occurrence_for_delivery(schedule: ReminderSchedule, delivery: ReminderDelivery, now: datetime) -> SourceOccurrence | None:
    key = delivery.occurrence_key.split("#snooze-", 1)[0]
    if schedule.target_type == "standalone":
        return SourceOccurrence(key, schedule.title or "Напоминание", schedule.timezone_name)
    occurrences = resolve_target(schedule, now=now, end_at=now + timedelta(days=2), lock=True)
    if occurrences is None:
        return None
    return next((item for item in occurrences if item.occurrence_key == key or (schedule.applies_to == "single" and item.occurrence_key == "single")), None)


def _notification_title(schedule: ReminderSchedule, source: SourceOccurrence) -> str:
    label = (schedule.title or source.title or "Напоминание").strip()[:240]
    return f"Напоминание: {label}"[:300]


def deliver_claim(delivery_id: str, claim_token: str, *, now: datetime | None = None) -> str:
    now = _as_utc(now or utc_now())
    delivery = ReminderDelivery.query.filter_by(delivery_id=delivery_id).with_for_update().first()
    if not delivery or delivery.status != "claimed" or delivery.claim_token != claim_token:
        db.session.rollback()
        return "not_claimed"
    schedule = ReminderSchedule.query.filter_by(schedule_id=delivery.schedule_id).with_for_update().first()
    if not schedule or not schedule.is_active or schedule.deleted_at or schedule.generation != delivery.generation:
        delivery.status = "cancelled"
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return "cancelled"

    preference = _preference(delivery.owner_user_id, lock=True)
    if not preference.in_app_enabled:
        delivery.status = "cancelled"
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return "disabled"

    source = _occurrence_for_delivery(schedule, delivery, now)
    if source is None:
        schedule.is_active = False
        schedule.generation += 1
        schedule.revision += 1
        delivery.status = "cancelled"
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return "source_unavailable"
    is_snoozed = delivery.parent_delivery_id is not None or "#snooze-" in str(delivery.occurrence_key or "")
    occurrence_key_for_rule = delivery.occurrence_key.split("#snooze-", 1)[0]
    due = _due_for(schedule, source, occurrence_key_for_rule)
    if due is None:
        delivery.status = "skipped"
        delivery.last_error_code = "source_time_unavailable"
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return "skipped"
    if not is_snoozed and due != _as_utc(delivery.due_at):
        old_generation = schedule.generation
        schedule.generation += 1
        schedule.revision += 1
        _cancel_open_deliveries(schedule.schedule_id, generation=old_generation)
        delivery.status = "cancelled"
        delivery.claim_token = None
        delivery.claimed_until = None
        enqueue_outbox(event_type="source_changed", target_type=schedule.target_type,
                       target_id=schedule.target_id, owner_user_id=schedule.owner_user_id)
        db.session.commit()
        return "rescheduled"
    if is_snoozed:
        if not schedule.is_active or schedule.deleted_at:
            disposition = "cancelled"
        elif source.source_status.strip().upper() in {"SUBMITTED", "GRADED", "COMPLETED", "CANCELLED", "CANCELED", "EXPIRED"}:
            disposition = "skipped"
        else:
            disposition = None
    else:
        disposition = _source_is_stale(schedule, source, now, due)
    if disposition:
        delivery.status = disposition
        delivery.last_error_code = disposition
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return disposition

    target_due = _as_utc(delivery.due_at) if is_snoozed else due
    effective = _inside_quiet(target_due, preference)
    if effective > now:
        if not is_snoozed and source.starts_at and schedule.rule_kind == "relative" and schedule.relative_anchor == "start" and int(schedule.offset_seconds or 0) <= 0 and effective >= source.starts_at:
            delivery.status = "skipped"
            delivery.last_error_code = "quiet_hours_after_start"
            delivery.claim_token = None
            delivery.claimed_until = None
            db.session.commit()
            return "skipped"
        if not is_snoozed and source.deadline_at and effective >= source.deadline_at:
            delivery.status = "skipped"
            delivery.last_error_code = "quiet_hours_after_deadline"
            delivery.claim_token = None
            delivery.claimed_until = None
            db.session.commit()
            return "skipped"
        if effective > target_due + ORDINARY_GRACE:
            delivery.status = "expired"
            delivery.last_error_code = "quiet_hours_exceeded_grace"
            delivery.claim_token = None
            delivery.claimed_until = None
            db.session.commit()
            return "expired"
        delivery.status = "pending"
        delivery.not_before = effective
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return "quiet_hours_deferred"

    if delivery.notification_id:
        delivery.status = "sent"
        delivery.sent_at = delivery.sent_at or now
        delivery.claim_token = None
        delivery.claimed_until = None
        db.session.commit()
        return "already_notified"

    notification = UserNotification(
        user_id=delivery.owner_user_id,
        kind="timespace_reminder",
        title=_notification_title(schedule, source),
        body=(schedule.note or "Пора открыть BooStudy и проверить свои планы.")[:1000],
        link_url=source.link_url or "/schedule",
        meta={"source": "timespace_reminder", "reminder_delivery_id": delivery.delivery_id,
              "target_type": schedule.target_type},
        is_read=False,
        telegram_sent=False,
        created_at=now.replace(tzinfo=None),
    )
    db.session.add(notification)
    db.session.flush()
    delivery.notification_id = notification.notification_id
    delivery.status = "sent"
    delivery.sent_at = now
    delivery.claim_token = None
    delivery.claimed_until = None
    delivery.last_error_code = None
    delivery.diagnostic = None
    try:
        from app.telegram.delivery import enqueue_delivery
        from app.telegram.config import APP_URL
        zone_name = preference.timezone_name or "UTC"
        try:
            zone = ZoneInfo(zone_name)
        except Exception:
            zone = UTC
        local_dt = _as_utc(target_due).astimezone(zone)
        time_label = local_dt.strftime("%d.%m в %H:%M")
        label = html.escape((schedule.title or source.title or "Напоминание").strip()[:240])
        lines = [f"<b>Напоминание</b>", f"<b>{label}</b>", f"Время: {time_label}"]
        if schedule.note:
            lines.append(html.escape(str(schedule.note).strip()[:500]))
        rel_link = (source.link_url or "/schedule").strip()
        abs_link = rel_link if rel_link.startswith(("http://", "https://")) else f"{APP_URL.rstrip('/')}/{rel_link.lstrip('/')}"
        reply_markup = {"inline_keyboard": [[{"text": "Открыть расписание", "url": abs_link}]]}
        enqueue_delivery(
            delivery.owner_user_id,
            "\n".join(lines),
            kind="timespace_reminder",
            notification_id=notification.notification_id,
            dedupe_key=f"timespace_reminder:{delivery.delivery_id}",
            priority="high",
            reply_markup=reply_markup,
            meta={"source": "timespace_reminder", "reminder_delivery_id": delivery.delivery_id,
                  "target_type": schedule.target_type, "due_at": _as_utc(target_due).isoformat()},
        )
    except Exception:
        logger.exception("Failed to enqueue Telegram delivery for timespace reminder %s", delivery.delivery_id)
    db.session.commit()
    return "sent"


def dispatch_due(*, now: datetime | None = None, limit: int = MAX_BATCH) -> dict[str, int]:
    now = _as_utc(now or utc_now())
    result = {"claimed": 0, "sent": 0, "cancelled": 0, "skipped": 0, "expired": 0, "deferred": 0, "failed": 0}
    claims = claim_due_deliveries(now=now, limit=limit)
    result["claimed"] = len(claims)
    for delivery_id, token in claims:
        try:
            status = deliver_claim(delivery_id, token, now=now)
            if status == "sent" or status == "already_notified":
                result["sent"] += 1
            elif status in {"cancelled", "disabled", "source_unavailable", "rescheduled"}:
                result["cancelled"] += 1
            elif status == "expired":
                result["expired"] += 1
            elif status in {"skipped", "quiet_hours_after_start", "quiet_hours_after_deadline"}:
                result["skipped"] += 1
            elif status == "quiet_hours_deferred":
                result["deferred"] += 1
        except Exception:
            db.session.rollback()
            delivery = ReminderDelivery.query.filter_by(delivery_id=delivery_id, status="claimed", claim_token=token).with_for_update().first()
            if delivery:
                if delivery.attempt_count >= 8:
                    delivery.status = "expired"
                    delivery.last_error_code = "delivery_retry_limit"
                else:
                    delivery.status = "pending"
                    delivery.not_before = now + timedelta(seconds=min(900, 2 ** min(delivery.attempt_count, 9)))
                    delivery.last_error_code = "delivery_retryable"
                delivery.diagnostic = "in_app_transaction_failed"
                delivery.claim_token = None
                delivery.claimed_until = None
                db.session.commit()
            result["failed"] += 1
    return result


def process_reminders(*, now: datetime | None = None, limit: int = MAX_BATCH) -> dict[str, object]:
    now = _as_utc(now or utc_now())
    outbox = process_outbox(now=now, limit=limit)
    horizon = replenish_recurring_horizon(now=now, limit=limit)
    delivery = dispatch_due(now=now, limit=limit)
    return {"outbox": outbox, "replenished": horizon, "delivery": delivery}


def snooze_delivery(owner_user_id: int, delivery_id: str, *, minutes: int | None = None,
                    snooze_at: datetime | None = None, now: datetime | None = None) -> ReminderDelivery:
    now = _as_utc(now or utc_now())
    original = ReminderDelivery.query.filter_by(delivery_id=delivery_id, owner_user_id=owner_user_id).with_for_update().first()
    if not original or original.status != "sent":
        raise LookupError("Уведомление не найдено или уже нельзя отложить.")
    active = ReminderDelivery.query.filter_by(parent_delivery_id=original.delivery_id).filter(ReminderDelivery.status.in_(["pending", "claimed"])).first()
    if active:
        return active
    schedule = ReminderSchedule.query.filter_by(schedule_id=original.schedule_id, owner_user_id=owner_user_id, is_active=True, deleted_at=None).with_for_update().first()
    if not schedule:
        raise LookupError("Напоминание больше не активно.")
    source = _occurrence_for_delivery(schedule, original, now)
    if not source:
        raise LookupError("Связанный объект больше недоступен.")
    if snooze_at is not None:
        due = _as_utc(snooze_at)
    else:
        selected = max(1, min(int(minutes or 15), 1440))
        due = now + timedelta(minutes=selected)
    if due <= now or due > now + timedelta(days=30):
        raise ValueError("Время отложения должно быть в пределах следующих 30 дней.")
    preference = _preference(owner_user_id)
    effective = _inside_quiet(due, preference)
    occurrence = f"{original.occurrence_key}#snooze-{original.delivery_id}"
    prior_snoozes = ReminderDelivery.query.filter_by(parent_delivery_id=original.delivery_id).count()
    digest = hashlib.sha256(f"snooze:{original.delivery_id}:{prior_snoozes + 1}:{due.isoformat()}".encode()).hexdigest()
    row = ReminderDelivery(
        delivery_id=str(uuid.uuid4()), schedule_id=schedule.schedule_id, owner_user_id=owner_user_id,
        occurrence_key=occurrence, channel="in_app", due_at=due, not_before=effective,
        status="pending", generation=schedule.generation, attempt_count=0,
        idempotency_key=digest, parent_delivery_id=original.delivery_id, created_at=now,
    )
    db.session.add(row)
    try:
        db.session.commit()
        return row
    except Exception:
        db.session.rollback()
        active = ReminderDelivery.query.filter_by(parent_delivery_id=original.delivery_id).filter(ReminderDelivery.status.in_(["pending", "claimed"])).first()
        if active:
            return active
        raise
