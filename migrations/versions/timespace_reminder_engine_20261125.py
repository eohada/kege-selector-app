"""Add owner-private TimeSpace reminder schedules and durable deliveries.

Revision ID: timespace_reminders_20261125
Revises: timespace_personal_20261125
"""
from alembic import op
import sqlalchemy as sa


revision = "timespace_reminders_20261125"
down_revision = "timespace_personal_20261125"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "timespace_reminder_preferences",
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("in_app_enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("quiet_hours_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("quiet_start", sa.Time()),
        sa.Column("quiet_end", sa.Time()),
        sa.Column("timezone_name", sa.String(64), nullable=False, server_default="Europe/Moscow"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "quiet_hours_enabled = false OR (quiet_start IS NOT NULL AND quiet_end IS NOT NULL AND quiet_start <> quiet_end)",
            name="ck_timespace_reminder_quiet_hours",
        ),
    )

    op.create_table(
        "timespace_reminder_schedules",
        sa.Column("schedule_id", sa.String(36), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target_type", sa.String(32), nullable=False),
        sa.Column("target_id", sa.Integer()),
        sa.Column("occurrence_key", sa.String(80)),
        sa.Column("applies_to", sa.String(16), nullable=False, server_default="single"),
        sa.Column("rule_kind", sa.String(16), nullable=False),
        sa.Column("relative_anchor", sa.String(16)),
        sa.Column("offset_seconds", sa.Integer()),
        sa.Column("day_offset", sa.Integer()),
        sa.Column("local_time", sa.Time()),
        sa.Column("absolute_at", sa.DateTime(timezone=True)),
        sa.Column("repeat_rule", sa.JSON()),
        sa.Column("timezone_name", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200)),
        sa.Column("note", sa.String(1000)),
        sa.Column("channel", sa.String(16), nullable=False, server_default="in_app"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("generation", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("materialized_until", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("request_fingerprint", sa.String(64)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_reminder_idempotency"),
        sa.CheckConstraint(
            "(target_type = 'standalone' AND target_id IS NULL AND applies_to = 'single' AND occurrence_key IS NULL) OR "
            "(target_type <> 'standalone' AND target_id IS NOT NULL)",
            name="ck_timespace_reminder_target_form",
        ),
        sa.CheckConstraint("applies_to IN ('single', 'series')", name="ck_timespace_reminder_applies_to"),
        sa.CheckConstraint(
            "(rule_kind = 'absolute' AND absolute_at IS NOT NULL AND relative_anchor IS NULL AND offset_seconds IS NULL AND day_offset IS NULL) OR "
            "(rule_kind = 'relative' AND absolute_at IS NULL AND repeat_rule IS NULL AND relative_anchor IN ('start', 'deadline', 'date') AND "
            "((relative_anchor = 'date' AND day_offset IS NOT NULL AND local_time IS NOT NULL AND offset_seconds IS NULL) OR "
            "(relative_anchor <> 'date' AND offset_seconds IS NOT NULL AND day_offset IS NULL)))",
            name="ck_timespace_reminder_rule_form",
        ),
        sa.CheckConstraint("channel = 'in_app'", name="ck_timespace_reminder_channel"),
    )
    op.create_index("ix_timespace_reminder_owner_target", "timespace_reminder_schedules", ["owner_user_id", "target_type", "target_id", "is_active"])
    op.create_index("ix_timespace_reminder_owner_active", "timespace_reminder_schedules", ["owner_user_id", "is_active", "deleted_at"])

    op.create_table(
        "timespace_reminder_deliveries",
        sa.Column("delivery_id", sa.String(36), primary_key=True),
        sa.Column("schedule_id", sa.String(36), sa.ForeignKey("timespace_reminder_schedules.schedule_id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("occurrence_key", sa.String(80), nullable=False, server_default="single"),
        sa.Column("channel", sa.String(16), nullable=False, server_default="in_app"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("claim_token", sa.String(36)),
        sa.Column("claimed_until", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(200), nullable=False, unique=True),
        sa.Column("parent_delivery_id", sa.String(36), sa.ForeignKey("timespace_reminder_deliveries.delivery_id", ondelete="SET NULL")),
        sa.Column("notification_id", sa.Integer(), sa.ForeignKey("UserNotifications.notification_id", ondelete="SET NULL"), unique=True),
        sa.Column("last_error_code", sa.String(64)),
        sa.Column("diagnostic", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("schedule_id", "occurrence_key", "generation", "channel", name="uq_timespace_delivery_occurrence_generation"),
        sa.CheckConstraint("channel = 'in_app'", name="ck_timespace_delivery_channel"),
        sa.CheckConstraint("status IN ('pending', 'claimed', 'sent', 'skipped', 'expired', 'cancelled')", name="ck_timespace_delivery_status"),
    )
    op.create_index("ix_timespace_delivery_due", "timespace_reminder_deliveries", ["status", "not_before"])
    op.create_index("ix_timespace_delivery_owner", "timespace_reminder_deliveries", ["owner_user_id", "status", "created_at"])
    op.create_index("ix_timespace_delivery_lease", "timespace_reminder_deliveries", ["status", "claimed_until"])
    op.create_index(
        "uq_timespace_delivery_active_snooze", "timespace_reminder_deliveries", ["parent_delivery_id"], unique=True,
        postgresql_where=sa.text("parent_delivery_id IS NOT NULL AND status IN ('pending', 'claimed')"),
        sqlite_where=sa.text("parent_delivery_id IS NOT NULL AND status IN ('pending', 'claimed')"),
    )

    op.create_table(
        "timespace_reminder_outbox",
        sa.Column("outbox_id", sa.String(36), primary_key=True),
        sa.Column("event_type", sa.String(24), nullable=False),
        sa.Column("target_type", sa.String(32), nullable=False),
        sa.Column("target_id", sa.Integer()),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE")),
        sa.Column("schedule_id", sa.String(36), sa.ForeignKey("timespace_reminder_schedules.schedule_id", ondelete="CASCADE")),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_token", sa.String(36)),
        sa.Column("claimed_until", sa.DateTime(timezone=True)),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error_code", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('pending', 'claimed', 'processed', 'failed')", name="ck_timespace_reminder_outbox_status"),
    )
    op.create_index("ix_timespace_reminder_outbox_claim", "timespace_reminder_outbox", ["status", "available_at", "claimed_until"])


def downgrade():
    raise RuntimeError("TimeSpace reminder data is retained; disable the reminder feature instead of dropping its tables.")
