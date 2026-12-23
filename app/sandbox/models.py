from __future__ import annotations

from core.db_models import JSONBCompat, db, moscow_now
from sqlalchemy import Index, text
from sqlalchemy.orm import deferred


class SandboxWorkspace(db.Model):
    __tablename__ = "sandbox_workspaces"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(
        db.Integer,
        db.ForeignKey("Users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = db.Column(db.String(120), nullable=False)
    document_state = db.Column(JSONBCompat, nullable=False)
    document_version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    preview_svg = deferred(db.Column(db.Text, nullable=True))
    preview_available = db.Column(db.Boolean, nullable=False, default=False, server_default="false")
    preview_document_version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    preview_generated_at = db.Column(db.DateTime(timezone=True), nullable=True)
    archived_at = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    deleted_at = db.Column(db.DateTime(timezone=True), nullable=True, index=True)
    last_opened_at = db.Column(db.DateTime(timezone=True), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=moscow_now,
        onupdate=moscow_now,
        index=True,
    )

    owner = db.relationship("User", foreign_keys=[owner_user_id])
    operations = db.relationship(
        "SandboxWorkspaceOperation",
        back_populates="workspace",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="SandboxWorkspaceOperation.version",
    )
    page_states = db.relationship(
        "SandboxWorkspacePageState",
        back_populates="workspace",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    __table_args__ = (
        db.Index("ix_sandbox_workspace_owner_updated", "owner_user_id", "updated_at"),
        db.Index("ix_sandbox_workspace_owner_deleted", "owner_user_id", "deleted_at"),
    )


class SandboxWorkspaceOperation(db.Model):
    __tablename__ = "sandbox_workspace_operations"

    id = db.Column(db.Integer, primary_key=True)
    workspace_id = db.Column(
        db.Integer,
        db.ForeignKey("sandbox_workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    operation_id = db.Column(db.String(96), nullable=False)
    version = db.Column(db.Integer, nullable=False)
    actor_user_id = db.Column(
        db.Integer,
        db.ForeignKey("Users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    operation_type = db.Column(db.String(64), nullable=False)
    payload = db.Column(JSONBCompat, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now, index=True)

    workspace = db.relationship("SandboxWorkspace", back_populates="operations")
    actor = db.relationship("User", foreign_keys=[actor_user_id])

    __table_args__ = (
        db.UniqueConstraint("workspace_id", "operation_id", name="uq_sandbox_operation_id"),
        db.UniqueConstraint("workspace_id", "version", name="uq_sandbox_operation_version"),
    )


class SandboxWorkspacePageState(db.Model):
    __tablename__ = "sandbox_workspace_page_states"

    id = db.Column(db.Integer, primary_key=True)
    workspace_id = db.Column(
        db.Integer,
        db.ForeignKey("sandbox_workspaces.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    page_id = db.Column(db.String(64), nullable=False)
    state = db.Column(JSONBCompat, nullable=False, default=dict)
    version = db.Column(db.Integer, nullable=False, default=0, server_default="0")
    last_saved_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("Users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now, onupdate=moscow_now)

    workspace = db.relationship("SandboxWorkspace", back_populates="page_states")
    last_saved_by = db.relationship("User", foreign_keys=[last_saved_by_user_id])

    __table_args__ = (
        db.UniqueConstraint("workspace_id", "page_id", name="uq_sandbox_page_state"),
        db.Index("ix_sandbox_page_state_workspace_updated", "workspace_id", "updated_at"),
    )


class SandboxWorkspaceAsset(db.Model):
    __tablename__ = "sandbox_workspace_assets"

    id = db.Column(db.String(36), primary_key=True)
    workspace_id = db.Column(db.Integer, db.ForeignKey("sandbox_workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    storage_key = db.Column(db.String(640), nullable=False)
    original_name = db.Column(db.String(240), nullable=False)
    mime_type = db.Column(db.String(120), nullable=False)
    byte_size = db.Column(db.Integer, nullable=False)
    created_by_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="SET NULL"), nullable=True)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now, index=True)

    workspace = db.relationship("SandboxWorkspace")
    owner = db.relationship("User", foreign_keys=[owner_user_id])
    created_by = db.relationship("User", foreign_keys=[created_by_user_id])

    __table_args__ = (
        Index("ix_sandbox_asset_workspace_created", "workspace_id", "created_at"),
    )


class SandboxWorkspaceAccessRequest(db.Model):
    __tablename__ = "sandbox_workspace_access_requests"

    id = db.Column(db.String(36), primary_key=True)
    workspace_id = db.Column(db.Integer, db.ForeignKey("sandbox_workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    requester_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    requester_role = db.Column(db.String(24), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="pending", index=True)
    message = db.Column(db.String(500), nullable=True)
    requested_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    resolved_at = db.Column(db.DateTime(timezone=True), nullable=True)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=True)

    workspace = db.relationship("SandboxWorkspace")
    owner = db.relationship("User", foreign_keys=[owner_user_id])
    requester = db.relationship("User", foreign_keys=[requester_user_id])

    __table_args__ = (
        Index("ix_sandbox_access_request_owner_status", "owner_user_id", "status", "requested_at"),
        Index(
            "uq_sandbox_access_request_pending",
            "workspace_id",
            "requester_user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )


class SandboxWorkspaceCollaborationSession(db.Model):
    __tablename__ = "sandbox_workspace_collaboration_sessions"

    id = db.Column(db.String(36), primary_key=True)
    workspace_id = db.Column(db.Integer, db.ForeignKey("sandbox_workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    owner_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    participant_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    access_request_id = db.Column(db.String(36), db.ForeignKey("sandbox_workspace_access_requests.id", ondelete="SET NULL"), nullable=True)
    participant_role = db.Column(db.String(24), nullable=False)
    status = db.Column(db.String(16), nullable=False, default="active", index=True)
    accepted_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False, index=True)
    closed_at = db.Column(db.DateTime(timezone=True), nullable=True)
    revoked_at = db.Column(db.DateTime(timezone=True), nullable=True)

    workspace = db.relationship("SandboxWorkspace")
    owner = db.relationship("User", foreign_keys=[owner_user_id])
    participant = db.relationship("User", foreign_keys=[participant_user_id])
    access_request = db.relationship("SandboxWorkspaceAccessRequest")

    __table_args__ = (
        Index("ix_sandbox_collaboration_workspace_status", "workspace_id", "status", "expires_at"),
        Index("ix_sandbox_collaboration_participant_status", "participant_user_id", "status", "expires_at"),
        Index(
            "uq_sandbox_collab_active_participant",
            "workspace_id",
            "participant_user_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )


class SandboxWorkspaceAuditEvent(db.Model):
    __tablename__ = "sandbox_workspace_audit_events"

    id = db.Column(db.Integer, primary_key=True)
    workspace_id = db.Column(db.Integer, db.ForeignKey("sandbox_workspaces.id", ondelete="CASCADE"), nullable=False, index=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)
    collaboration_session_id = db.Column(db.String(36), db.ForeignKey("sandbox_workspace_collaboration_sessions.id", ondelete="SET NULL"), nullable=True)
    action = db.Column(db.String(48), nullable=False)
    metadata_json = db.Column(JSONBCompat, nullable=False, default=dict)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now, index=True)

    workspace = db.relationship("SandboxWorkspace")
    actor = db.relationship("User", foreign_keys=[actor_user_id])
    collaboration_session = db.relationship("SandboxWorkspaceCollaborationSession")


class SandboxSkillTaskBinding(db.Model):
    __tablename__ = "sandbox_skill_task_bindings"

    id = db.Column(db.Integer, primary_key=True)
    skill_id = db.Column(db.Integer, db.ForeignKey("ExamSkills.skill_id", ondelete="CASCADE"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("Tasks.task_id", ondelete="CASCADE"), nullable=False, index=True)
    task_fingerprint = db.Column(db.String(64), nullable=False)
    checker_id = db.Column(db.String(80), nullable=False)
    checker_version = db.Column(db.String(40), nullable=False)
    source_reference = db.Column(db.String(240), nullable=False)
    feedback_text = db.Column(db.String(2000), nullable=True)
    verified_by_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="SET NULL"), nullable=True, index=True)
    verified_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)

    skill = db.relationship("ExamSkill")
    task = db.relationship("Tasks")
    verified_by = db.relationship("User", foreign_keys=[verified_by_user_id])

    __table_args__ = (
        db.UniqueConstraint("skill_id", "task_id", name="uq_sandbox_skill_task_binding"),
        Index("ix_sandbox_skill_binding_active", "skill_id", "is_active"),
    )


class SandboxPracticeSession(db.Model):
    __tablename__ = "sandbox_practice_sessions"

    id = db.Column(db.String(36), primary_key=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = db.Column(db.Integer, db.ForeignKey("ExamSkills.skill_id", ondelete="RESTRICT"), nullable=False, index=True)
    mode = db.Column(db.String(24), nullable=False, default="practice")
    status = db.Column(db.String(16), nullable=False, default="active", index=True)
    current_task_id = db.Column(db.Integer, db.ForeignKey("Tasks.task_id", ondelete="SET NULL"), nullable=True)
    seen_task_ids = db.Column(JSONBCompat, nullable=False, default=list)
    started_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    last_activity_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now, index=True)
    completed_at = db.Column(db.DateTime(timezone=True), nullable=True)

    student = db.relationship("User", foreign_keys=[student_user_id])
    skill = db.relationship("ExamSkill")
    current_task = db.relationship("Tasks")
    attempts = db.relationship("SandboxPracticeAttempt", back_populates="session", cascade="all, delete-orphan")

    __table_args__ = (
        Index("ix_sandbox_practice_student_skill_status", "student_user_id", "skill_id", "status"),
        Index(
            "uq_sandbox_practice_active_student_skill",
            "student_user_id",
            "skill_id",
            "mode",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )


class SandboxPracticeAttempt(db.Model):
    __tablename__ = "sandbox_practice_attempts"

    id = db.Column(db.Integer, primary_key=True)
    attempt_id = db.Column(db.String(36), nullable=False, unique=True)
    session_id = db.Column(db.String(36), db.ForeignKey("sandbox_practice_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    student_user_id = db.Column(db.Integer, db.ForeignKey("Users.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = db.Column(db.Integer, db.ForeignKey("ExamSkills.skill_id", ondelete="RESTRICT"), nullable=False, index=True)
    task_id = db.Column(db.Integer, db.ForeignKey("Tasks.task_id", ondelete="RESTRICT"), nullable=False, index=True)
    attempt_number = db.Column(db.Integer, nullable=False)
    submitted_answer = db.Column(db.Text, nullable=False)
    is_correct = db.Column(db.Boolean, nullable=False)
    score = db.Column(db.Float, nullable=False, default=0)
    max_score = db.Column(db.Float, nullable=False, default=1)
    hints_used = db.Column(db.Integer, nullable=False, default=0)
    answer_revealed = db.Column(db.Boolean, nullable=False, default=False)
    independent_evidence = db.Column(db.Boolean, nullable=False, default=True)
    checker_id = db.Column(db.String(80), nullable=False)
    checker_version = db.Column(db.String(40), nullable=False)
    task_fingerprint = db.Column(db.String(64), nullable=False)
    idempotency_key = db.Column(db.String(96), nullable=False)
    request_fingerprint = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now, index=True)

    session = db.relationship("SandboxPracticeSession", back_populates="attempts")
    student = db.relationship("User", foreign_keys=[student_user_id])
    skill = db.relationship("ExamSkill")
    task = db.relationship("Tasks")

    __table_args__ = (
        db.UniqueConstraint("student_user_id", "idempotency_key", name="uq_sandbox_attempt_idempotency"),
        db.UniqueConstraint("session_id", "task_id", "attempt_number", name="uq_sandbox_session_task_attempt"),
        Index("ix_sandbox_attempt_student_skill_created", "student_user_id", "skill_id", "created_at"),
    )


class SandboxWorkspaceFolder(db.Model):
    __tablename__ = "sandbox_workspace_folders"

    id = db.Column(db.Integer, primary_key=True)
    owner_user_id = db.Column(
        db.Integer,
        db.ForeignKey("Users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name = db.Column(db.String(60), nullable=False)
    color = db.Column(db.String(16), nullable=False, default="indigo", server_default="indigo")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=moscow_now)
    updated_at = db.Column(
        db.DateTime(timezone=True),
        nullable=False,
        default=moscow_now,
        onupdate=moscow_now,
    )

    owner = db.relationship("User", foreign_keys=[owner_user_id])

    __table_args__ = (
        db.UniqueConstraint("owner_user_id", "name", name="uq_sandbox_workspace_folder_owner_name"),
    )
