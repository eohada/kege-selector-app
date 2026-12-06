from __future__ import annotations

from sqlalchemy import ForeignKeyConstraint, Index, UniqueConstraint, text

from core.db_models import db, utc_now


class PersonalCalendar(db.Model):
    __tablename__ = "timespace_personal_calendars"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    color_token = db.Column(db.String(32), nullable=False, default="blue")
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    is_visible = db.Column(db.Boolean, nullable=False, default=True)
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    default_reminder_preferences = db.Column(db.JSON, nullable=False, default=dict)
    revision = db.Column(db.Integer, nullable=False, default=1)
    idempotency_key = db.Column(db.String(80))
    archived_at = db.Column(db.DateTime(timezone=True))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("id", "owner_user_id", name="uq_timespace_calendar_id_owner"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_calendar_idempotency"),
        db.Index("ix_timespace_calendar_owner_order", "owner_user_id", "sort_order", "id"),
        Index(
            "uq_timespace_calendar_default_owner", "owner_user_id", unique=True,
            postgresql_where=text("is_default = true AND deleted_at IS NULL"),
            sqlite_where=text("is_default = 1 AND deleted_at IS NULL"),
        ),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class PersonalEvent(db.Model):
    __tablename__ = "timespace_personal_events"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    calendar_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"), nullable=False)
    series_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_event_series.id", ondelete="RESTRICT"))
    occurrence_key = db.Column(db.String(80))
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    private_note = db.Column(db.Text)
    temporal_kind = db.Column(db.String(16), nullable=False)
    starts_at = db.Column(db.DateTime(timezone=True))
    ends_at = db.Column(db.DateTime(timezone=True))
    starts_on = db.Column(db.Date)
    ends_on = db.Column(db.Date)
    timezone_name = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(24), nullable=False, default="planned")
    color_token = db.Column(db.String(32))
    blocks_availability = db.Column(db.Boolean, nullable=False, default=False)
    revision = db.Column(db.Integer, nullable=False, default=1)
    idempotency_key = db.Column(db.String(80))
    archived_at = db.Column(db.DateTime(timezone=True))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    calendar = db.relationship("PersonalCalendar", foreign_keys=[calendar_id])
    __table_args__ = (
        ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_event_calendar_owner"),
        ForeignKeyConstraint(["series_id", "owner_user_id"], ["timespace_personal_event_series.id", "timespace_personal_event_series.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_event_series_owner"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_event_idempotency"),
        db.CheckConstraint(
            "(temporal_kind = 'interval' AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at AND starts_on IS NULL AND ends_on IS NULL) OR "
            "(temporal_kind = 'instant' AND starts_at IS NOT NULL AND ends_at IS NULL AND starts_on IS NULL AND ends_on IS NULL) OR "
            "(temporal_kind = 'all_day' AND starts_on IS NOT NULL AND ends_on IS NOT NULL AND ends_on > starts_on AND starts_at IS NULL AND ends_at IS NULL)",
            name="ck_timespace_event_temporal_form",
        ),
        db.Index("ix_timespace_event_owner_start", "owner_user_id", "starts_at"),
        db.Index("ix_timespace_event_owner_dates", "owner_user_id", "starts_on", "ends_on"),
        db.Index("ix_timespace_event_series_occurrence", "series_id", "occurrence_key", unique=True),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class PersonalEventSeries(db.Model):
    __tablename__ = "timespace_personal_event_series"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    calendar_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"), nullable=False)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    private_note = db.Column(db.Text)
    timezone_name = db.Column(db.String(64), nullable=False)
    starts_on = db.Column(db.Date, nullable=False)
    starts_local_time = db.Column(db.Time)
    occurrence_key_time = db.Column(db.Time)
    fold_policy = db.Column(db.Integer, nullable=False, default=0)
    duration_minutes = db.Column(db.Integer)
    all_day_days = db.Column(db.Integer)
    recurrence = db.Column(db.JSON, nullable=False)
    color_token = db.Column(db.String(32))
    blocks_availability = db.Column(db.Boolean, nullable=False, default=False)
    status = db.Column(db.String(24), nullable=False, default="planned")
    revision = db.Column(db.Integer, nullable=False, default=1)
    idempotency_key = db.Column(db.String(80))
    archived_at = db.Column(db.DateTime(timezone=True))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("id", "owner_user_id", name="uq_timespace_series_id_owner"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_series_idempotency"),
        ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_series_calendar_owner"),
        db.CheckConstraint(
            "(starts_local_time IS NOT NULL AND duration_minutes > 0 AND all_day_days IS NULL) OR "
            "(starts_local_time IS NULL AND duration_minutes IS NULL AND all_day_days > 0)",
            name="ck_timespace_series_temporal_form",
        ),
        db.CheckConstraint("fold_policy IN (0, 1)", name="ck_timespace_series_fold_policy"),
        db.Index("ix_timespace_series_owner_start", "owner_user_id", "starts_on"),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class PersonalEventException(db.Model):
    __tablename__ = "timespace_personal_event_exceptions"

    id = db.Column(db.Integer, primary_key=True)
    series_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_event_series.id", ondelete="CASCADE"), nullable=False)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    occurrence_key = db.Column(db.String(80), nullable=False)
    canceled = db.Column(db.Boolean, nullable=False, default=False)
    override = db.Column(db.JSON, nullable=False, default=dict)
    revision = db.Column(db.Integer, nullable=False, default=1)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        ForeignKeyConstraint(["series_id", "owner_user_id"], ["timespace_personal_event_series.id", "timespace_personal_event_series.owner_user_id"], ondelete="CASCADE", name="fk_timespace_exception_series_owner"),
        db.UniqueConstraint("series_id", "occurrence_key", name="uq_timespace_exception_occurrence"),
        db.Index("ix_timespace_exception_owner", "owner_user_id", "series_id"),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class PersonalTask(db.Model):
    __tablename__ = "timespace_personal_tasks"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    calendar_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"))
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text)
    checklist = db.Column(db.JSON, nullable=False, default=list)
    status = db.Column(db.String(20), nullable=False, default="active")
    priority = db.Column(db.String(12), nullable=False, default="normal")
    planned_on = db.Column(db.Date)
    deadline_at = db.Column(db.DateTime(timezone=True))
    timezone_name = db.Column(db.String(64), nullable=False)
    completed_at = db.Column(db.DateTime(timezone=True))
    revision = db.Column(db.Integer, nullable=False, default=1)
    idempotency_key = db.Column(db.String(80))
    archived_at = db.Column(db.DateTime(timezone=True))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    __table_args__ = (
        UniqueConstraint("id", "owner_user_id", name="uq_timespace_task_id_owner"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_task_idempotency"),
        ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_task_calendar_owner"),
        db.Index("ix_timespace_task_owner_inbox", "owner_user_id", "status", "planned_on"),
        db.Index("ix_timespace_task_owner_deleted", "owner_user_id", "deleted_at"),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class PlannedTaskBlock(db.Model):
    __tablename__ = "timespace_planned_task_blocks"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_tasks.id", ondelete="RESTRICT"), nullable=False)
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    timezone_name = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="planned")
    revision = db.Column(db.Integer, nullable=False, default=1)
    idempotency_key = db.Column(db.String(80))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    task = db.relationship("PersonalTask", foreign_keys=[task_id])
    __table_args__ = (
        ForeignKeyConstraint(["task_id", "owner_user_id"], ["timespace_personal_tasks.id", "timespace_personal_tasks.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_block_task_owner"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_block_idempotency"),
        db.CheckConstraint("ends_at > starts_at", name="ck_timespace_task_block_interval"),
        db.Index("ix_timespace_task_block_owner_start", "owner_user_id", "starts_at"),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}


class StudySession(db.Model):
    __tablename__ = "timespace_study_sessions"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False)
    calendar_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_calendars.id", ondelete="RESTRICT"), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey("timespace_personal_tasks.id", ondelete="RESTRICT"))
    source_type = db.Column(db.String(32))
    source_id = db.Column(db.Integer)
    title = db.Column(db.String(200), nullable=False)
    goal = db.Column(db.Text)
    starts_at = db.Column(db.DateTime(timezone=True), nullable=False)
    ends_at = db.Column(db.DateTime(timezone=True), nullable=False)
    timezone_name = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="planned")
    completed_at = db.Column(db.DateTime(timezone=True))
    revision = db.Column(db.Integer, nullable=False, default=1)
    idempotency_key = db.Column(db.String(80))
    deleted_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now)

    task = db.relationship("PersonalTask", foreign_keys=[task_id])
    __table_args__ = (
        ForeignKeyConstraint(["calendar_id", "owner_user_id"], ["timespace_personal_calendars.id", "timespace_personal_calendars.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_study_calendar_owner"),
        ForeignKeyConstraint(["task_id", "owner_user_id"], ["timespace_personal_tasks.id", "timespace_personal_tasks.owner_user_id"], ondelete="RESTRICT", name="fk_timespace_study_task_owner"),
        UniqueConstraint("owner_user_id", "idempotency_key", name="uq_timespace_study_idempotency"),
        db.CheckConstraint("ends_at > starts_at", name="ck_timespace_study_session_interval"),
        db.CheckConstraint("(source_type IS NULL AND source_id IS NULL) OR (source_type IS NOT NULL AND source_id IS NOT NULL)", name="ck_timespace_study_source_pair"),
        db.Index("ix_timespace_study_owner_start", "owner_user_id", "starts_at"),
        db.Index("ix_timespace_study_source", "source_type", "source_id"),
    )

    __mapper_args__ = {"version_id_col": revision, "version_id_generator": False}
