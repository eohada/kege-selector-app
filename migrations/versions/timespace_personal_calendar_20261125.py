"""Additive personal calendar domain for TimeSpace Phase II.

Revision ID: timespace_personal_20261125
Revises: 20261205_admin_support_core
"""
from alembic import op
import sqlalchemy as sa


revision = "timespace_personal_20261125"
down_revision = "20261205_admin_support_core"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "timespace_personal_calendars",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("color_token", sa.String(32), nullable=False, server_default="blue"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_visible", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_reminder_preferences", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("id", "owner_user_id", name="uq_timespace_calendar_id_owner"),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_calendar_idempotency"),
    )
    op.create_index("ix_timespace_calendar_owner_order", "timespace_personal_calendars", ["owner_user_id", "sort_order", "id"])
    op.create_index(
        "uq_timespace_calendar_default_owner", "timespace_personal_calendars", ["owner_user_id"], unique=True,
        postgresql_where=sa.text("is_default = true AND deleted_at IS NULL"),
        sqlite_where=sa.text("is_default = 1 AND deleted_at IS NULL"),
    )

    op.create_table(
        "timespace_personal_event_series",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("calendar_id", sa.Integer(), sa.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()), sa.Column("private_note", sa.Text()),
        sa.Column("timezone_name", sa.String(64), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=False), sa.Column("starts_local_time", sa.Time()),
        sa.Column("occurrence_key_time", sa.Time()),
        sa.Column("fold_policy", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_minutes", sa.Integer()), sa.Column("all_day_days", sa.Integer()),
        sa.Column("recurrence", sa.JSON(), nullable=False), sa.Column("color_token", sa.String(32)),
        sa.Column("blocks_availability", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(24), nullable=False, server_default="planned"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("archived_at", sa.DateTime(timezone=True)), sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("id", "owner_user_id", name="uq_timespace_series_id_owner"),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_series_idempotency"),
        sa.ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_series_calendar_owner"),
        sa.CheckConstraint(
            "(starts_local_time IS NOT NULL AND duration_minutes > 0 AND all_day_days IS NULL) OR "
            "(starts_local_time IS NULL AND duration_minutes IS NULL AND all_day_days > 0)",
            name="ck_timespace_series_temporal_form",
        ),
        sa.CheckConstraint("fold_policy IN (0, 1)", name="ck_timespace_series_fold_policy"),
    )
    op.create_index("ix_timespace_series_owner_start", "timespace_personal_event_series", ["owner_user_id", "starts_on"])

    op.create_table(
        "timespace_personal_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("calendar_id", sa.Integer(), sa.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("series_id", sa.Integer(), sa.ForeignKey("timespace_personal_event_series.id", ondelete="RESTRICT")),
        sa.Column("occurrence_key", sa.String(80)), sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text()), sa.Column("private_note", sa.Text()),
        sa.Column("temporal_kind", sa.String(16), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True)), sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.Column("starts_on", sa.Date()), sa.Column("ends_on", sa.Date()),
        sa.Column("timezone_name", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False, server_default="planned"),
        sa.Column("color_token", sa.String(32)),
        sa.Column("blocks_availability", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("archived_at", sa.DateTime(timezone=True)), sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_event_calendar_owner"),
        sa.ForeignKeyConstraint(["series_id", "owner_user_id"], ["timespace_personal_event_series.id", "timespace_personal_event_series.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_event_series_owner"),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_event_idempotency"),
        sa.CheckConstraint(
            "(temporal_kind = 'interval' AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at AND starts_on IS NULL AND ends_on IS NULL) OR "
            "(temporal_kind = 'instant' AND starts_at IS NOT NULL AND ends_at IS NULL AND starts_on IS NULL AND ends_on IS NULL) OR "
            "(temporal_kind = 'all_day' AND starts_on IS NOT NULL AND ends_on IS NOT NULL AND ends_on > starts_on AND starts_at IS NULL AND ends_at IS NULL)",
            name="ck_timespace_event_temporal_form",
        ),
    )
    op.create_index("ix_timespace_event_owner_start", "timespace_personal_events", ["owner_user_id", "starts_at"])
    op.create_index("ix_timespace_event_owner_dates", "timespace_personal_events", ["owner_user_id", "starts_on", "ends_on"])
    op.create_index("ix_timespace_event_series_occurrence", "timespace_personal_events", ["series_id", "occurrence_key"], unique=True)

    op.create_table(
        "timespace_personal_event_exceptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("series_id", sa.Integer(), sa.ForeignKey("timespace_personal_event_series.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("occurrence_key", sa.String(80), nullable=False),
        sa.Column("canceled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("override", sa.JSON(), nullable=False), sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["series_id", "owner_user_id"], ["timespace_personal_event_series.id", "timespace_personal_event_series.owner_user_id"], ondelete="CASCADE", name="fk_timespace_exception_series_owner"),
        sa.UniqueConstraint("series_id", "occurrence_key", name="uq_timespace_exception_occurrence"),
    )
    op.create_index("ix_timespace_exception_owner", "timespace_personal_event_exceptions", ["owner_user_id", "series_id"])

    op.create_table(
        "timespace_personal_tasks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("calendar_id", sa.Integer(), sa.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT")),
        sa.Column("title", sa.String(200), nullable=False), sa.Column("description", sa.Text()),
        sa.Column("checklist", sa.JSON(), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("priority", sa.String(12), nullable=False, server_default="normal"),
        sa.Column("planned_on", sa.Date()), sa.Column("deadline_at", sa.DateTime(timezone=True)),
        sa.Column("timezone_name", sa.String(64), nullable=False), sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("archived_at", sa.DateTime(timezone=True)), sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("id", "owner_user_id", name="uq_timespace_task_id_owner"),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_task_idempotency"),
        sa.ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_task_calendar_owner"),
    )
    op.create_index("ix_timespace_task_owner_inbox", "timespace_personal_tasks", ["owner_user_id", "status", "planned_on"])
    op.create_index("ix_timespace_task_owner_deleted", "timespace_personal_tasks", ["owner_user_id", "deleted_at"])

    op.create_table(
        "timespace_planned_task_blocks",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("timespace_personal_tasks.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False), sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone_name", sa.String(64), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"), sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["task_id", "owner_user_id"], ["timespace_personal_tasks.id", "timespace_personal_tasks.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_block_task_owner"),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_block_idempotency"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_timespace_task_block_interval"),
    )
    op.create_index("ix_timespace_task_block_owner_start", "timespace_planned_task_blocks", ["owner_user_id", "starts_at"])

    op.create_table(
        "timespace_study_sessions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("calendar_id", sa.Integer(), sa.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("timespace_personal_tasks.id", ondelete="RESTRICT")),
        sa.Column("source_type", sa.String(32)), sa.Column("source_id", sa.Integer()),
        sa.Column("title", sa.String(200), nullable=False), sa.Column("goal", sa.Text()),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False), sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("timezone_name", sa.String(64), nullable=False), sa.Column("status", sa.String(20), nullable=False, server_default="planned"),
        sa.Column("completed_at", sa.DateTime(timezone=True)), sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("idempotency_key", sa.String(80)),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_study_calendar_owner"),
        sa.ForeignKeyConstraint(["task_id", "owner_user_id"], ["timespace_personal_tasks.id", "timespace_personal_tasks.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_study_task_owner"),
        sa.UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_study_idempotency"),
        sa.CheckConstraint("ends_at > starts_at", name="ck_timespace_study_session_interval"),
        sa.CheckConstraint("(source_type IS NULL AND source_id IS NULL) OR (source_type IS NOT NULL AND source_id IS NOT NULL)", name="ck_timespace_study_source_pair"),
    )
    op.create_index("ix_timespace_study_owner_start", "timespace_study_sessions", ["owner_user_id", "starts_at"])
    op.create_index("ix_timespace_study_source", "timespace_study_sessions", ["source_type", "source_id"])


def downgrade():
    # Preserve user-owned data. Operational rollback is feature-flag disablement.
    raise RuntimeError("TimeSpace user data is preserved; disable the feature instead of downgrading.")
