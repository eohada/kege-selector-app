"""Durable, owner-private reminder schedules and in-app deliveries."""
from __future__ import annotations

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint, text

from core.db_models import db, utc_now


class TimeSpaceReminderPreference(db.Model):
    __tablename__ = "timespace_reminder_preferences"

    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), primary_key=True)
    in_app_enabled = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    quiet_hours_enabled = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    quiet_start = db.Column(db.Time)
    quiet_end = db.Column(db.Time)
    timezone_name = db.Column(db.String(64), nullable=False, default="Europe/Moscow", server_default="Europe/Moscow")
    revision = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        CheckConstraint(
            "quiet_hours_enabled = false OR (quiet_start IS NOT NULL AND quiet_end IS NOT NULL AND quiet_start <> quiet_end)",
            name="ck_timespace_reminder_quiet_hours",
        ),
    )


class ReminderSchedule(db.Model):
    __tablename__ = "timespace_reminder_schedules"

    schedule_id = db.Column(db.String(36), primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    target_type = db.Column(db.String(32), nullable=False)
    target_id = db.Column(db.Integer)
    occurrence_key = db.Column(db.String(80))
    applies_to = db.Column(db.String(16), nullable=False, default="single", server_default="single")
    rule_kind = db.Column(db.String(16), nullable=False)
    relative_anchor = db.Column(db.String(16))
    offset_seconds = db.Column(db.Integer)
    day_offset = db.Column(db.Integer)
    local_time = db.Column(db.Time)
    absolute_at = db.Column(db.DateTime(timezone=True))
    repeat_rule = db.Column(db.JSON(none_as_null=True))
    timezone_name = db.Column(db.String(64), nullable=False)
    title = db.Column(db.String(200))
    note = db.Column(db.String(1000))
    channel = db.Column(db.String(16), nullable=False, default="in_app", server_default="in_app")
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default=db.true())
    generation = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    revision = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    materialized_until = db.Column(db.DateTime(timezone=True))
    idempotency_key = db.Column(db.String(80))
    request_fingerprint = db.Column(db.String(64))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_reminder_idempotency"),
        CheckConstraint(
            "(target_type = 'standalone' AND target_id IS NULL AND applies_to = 'single' AND occurrence_key IS NULL) OR "
            "(target_type <> 'standalone' AND target_id IS NOT NULL)",
            name="ck_timespace_reminder_target_form",
        ),
        CheckConstraint("applies_to IN ('single', 'series')", name="ck_timespace_reminder_applies_to"),
        CheckConstraint(
            "(rule_kind = 'absolute' AND absolute_at IS NOT NULL AND relative_anchor IS NULL AND offset_seconds IS NULL AND day_offset IS NULL) OR "
            "(rule_kind = 'relative' AND absolute_at IS NULL AND repeat_rule IS NULL AND relative_anchor IN ('start', 'deadline', 'date') AND "
            "((relative_anchor = 'date' AND day_offset IS NOT NULL AND local_time IS NOT NULL AND offset_seconds IS NULL) OR "
            "(relative_anchor <> 'date' AND offset_seconds IS NOT NULL AND day_offset IS NULL)))",
            name="ck_timespace_reminder_rule_form",
        ),
        CheckConstraint("channel = 'in_app'", name="ck_timespace_reminder_channel"),
        Index("ix_timespace_reminder_owner_target", "owner_user_id", "target_type", "target_id", "is_active"),
        Index("ix_timespace_reminder_owner_active", "owner_user_id", "is_active", "deleted_at"),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class ReminderDelivery(db.Model):
    __tablename__ = "timespace_reminder_deliveries"

    delivery_id = db.Column(db.String(36), primary_key=True)
    schedule_id = db.Column(db.String(36), db.ForeignKey("timespace_reminder_schedules.schedule_id", ondelete="CASCADE"), nullable=False)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    occurrence_key = db.Column(db.String(80), nullable=False, default="single", server_default="single")
    channel = db.Column(db.String(16), nullable=False, default="in_app", server_default="in_app")
    due_at = db.Column(db.DateTime(timezone=True), nullable=False)
    not_before = db.Column(db.DateTime(timezone=True), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending", server_default="pending")
    generation = db.Column(db.Integer, nullable=False)
    attempt_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    claim_token = db.Column(db.String(36))
    claimed_until = db.Column(db.DateTime(timezone=True))
    idempotency_key = db.Column(db.String(200), nullable=False, unique=True)
    parent_delivery_id = db.Column(db.String(36), db.ForeignKey("timespace_reminder_deliveries.delivery_id", ondelete="SET NULL"))
    notification_id = db.Column(db.Integer, db.ForeignKey("UserNotifications.notification_id", ondelete="SET NULL"), unique=True)
    last_error_code = db.Column(db.String(64))
    diagnostic = db.Column(db.String(500))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    sent_at = db.Column(db.DateTime(timezone=True))

    schedule = db.relationship("ReminderSchedule", foreign_keys=[schedule_id])
    notification = db.relationship("UserNotification", foreign_keys=[notification_id])
    __table_args__ = (
        UniqueConstraint("schedule_id", "occurrence_key", "generation", "channel", name="uq_timespace_delivery_occurrence_generation"),
        CheckConstraint("channel = 'in_app'", name="ck_timespace_delivery_channel"),
        CheckConstraint("status IN ('pending', 'claimed', 'sent', 'skipped', 'expired', 'cancelled')", name="ck_timespace_delivery_status"),
        Index("ix_timespace_delivery_due", "status", "not_before"),
        Index("ix_timespace_delivery_owner", "owner_user_id", "status", "created_at"),
        Index("ix_timespace_delivery_lease", "status", "claimed_until"),
        Index(
            "uq_timespace_delivery_active_snooze", "parent_delivery_id", unique=True,
            postgresql_where=text("parent_delivery_id IS NOT NULL AND status IN ('pending', 'claimed')"),
            sqlite_where=text("parent_delivery_id IS NOT NULL AND status IN ('pending', 'claimed')"),
        ),
    )


class ReminderOutbox(db.Model):
    __tablename__ = "timespace_reminder_outbox"

    outbox_id = db.Column(db.String(36), primary_key=True)
    event_type = db.Column(db.String(24), nullable=False)
    target_type = db.Column(db.String(32), nullable=False)
    target_id = db.Column(db.Integer)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"))
    schedule_id = db.Column(db.String(36), db.ForeignKey("timespace_reminder_schedules.schedule_id", ondelete="CASCADE"))
    status = db.Column(db.String(16), nullable=False, default="pending", server_default="pending")
    available_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    claim_token = db.Column(db.String(36))
    claimed_until = db.Column(db.DateTime(timezone=True))
    attempt_count = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_error_code = db.Column(db.String(64))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    processed_at = db.Column(db.DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'claimed', 'processed', 'failed')", name="ck_timespace_reminder_outbox_status"),
        Index("ix_timespace_reminder_outbox_claim", "status", "available_at", "claimed_until"),
    )
