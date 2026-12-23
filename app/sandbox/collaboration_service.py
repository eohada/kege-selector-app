from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from app.models import db, moscow_now
from app.sandbox.models import (
    SandboxWorkspace,
    SandboxWorkspaceAccessRequest,
    SandboxWorkspaceAuditEvent,
    SandboxWorkspaceCollaborationSession,
)
from core.db_models import Enrollment, Student, TeacherStudent, User
from sqlalchemy.exc import IntegrityError

COLLABORATION_TTL = timedelta(minutes=120)


class CollaborationInputError(ValueError):
    pass


def _is_expired(value, now=None) -> bool:
    if value is None:
        return True
    current = now or moscow_now()
    comparable = value
    if comparable.tzinfo is None:
        comparable = comparable.replace(tzinfo=current.tzinfo)
    return comparable <= current


def staff_role(user: User) -> str | None:
    if user.is_chief_admin() or user.is_admin():
        return "admin"
    if user.is_creator():
        return "creator"
    roles = set(user.roles())
    if "teacher" in roles or "tutor" in roles:
        return "teacher"
    return None


def has_active_staff_relationship(staff_user_id: int, owner_user_id: int) -> bool:
    staff_user_id = int(staff_user_id)
    owner_user_id = int(owner_user_id)
    direct = TeacherStudent.query.filter_by(
        teacher_id=staff_user_id,
        student_id=owner_user_id,
        status="active",
    ).first()
    if direct:
        return True
    enrollment = Enrollment.query.filter_by(
        tutor_id=staff_user_id,
        student_id=owner_user_id,
        status="active",
    ).first()
    if enrollment:
        return True
    return bool(Student.query.filter_by(user_id=owner_user_id, mentor_id=staff_user_id, is_active=True).first())


def staff_can_view(user: User, workspace: SandboxWorkspace) -> bool:
    role = staff_role(user)
    if not role:
        return False
    if role in {"admin", "creator"}:
        return True
    return has_active_staff_relationship(user.id, workspace.owner_user_id)


def _audit(workspace: SandboxWorkspace, actor_user_id: int | None, action: str, *, session_id: str | None = None, metadata: dict | None = None) -> None:
    db.session.add(SandboxWorkspaceAuditEvent(
        workspace_id=int(workspace.id),
        actor_user_id=int(actor_user_id) if actor_user_id is not None else None,
        collaboration_session_id=session_id,
        action=str(action)[:48],
        metadata_json=metadata if isinstance(metadata, dict) else {},
        created_at=moscow_now(),
    ))


def audit_workspace_view(workspace: SandboxWorkspace, viewer_user_id: int) -> None:
    _audit(workspace, viewer_user_id, "read_only_view")
    db.session.commit()


def active_access_session(workspace: SandboxWorkspace, user: User) -> SandboxWorkspaceCollaborationSession | None:
    role = staff_role(user)
    if not role:
        return None
    now = moscow_now()
    sessions = SandboxWorkspaceCollaborationSession.query.filter_by(
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        participant_user_id=user.id,
        status="active",
    ).order_by(SandboxWorkspaceCollaborationSession.accepted_at.desc()).all()
    for row in sessions:
        relation_valid = role in {"admin", "creator"} or has_active_staff_relationship(user.id, workspace.owner_user_id)
        if not _is_expired(row.expires_at, now) and relation_valid:
            return row
        row.status = "expired" if _is_expired(row.expires_at, now) else "closed"
        row.closed_at = now
        if not relation_valid:
            row.revoked_at = now
            _audit(workspace, user.id, "relationship_revoked", session_id=row.id)
    if sessions:
        db.session.commit()
    return None


def resolve_workspace_capability(workspace: SandboxWorkspace, user: User) -> str | None:
    if int(user.id) == int(workspace.owner_user_id):
        return "owner"
    if not staff_can_view(user, workspace):
        return None
    if active_access_session(workspace, user):
        return "editor"
    return "viewer"


def create_access_request(workspace: SandboxWorkspace, requester: User, message: object = "") -> tuple[SandboxWorkspaceAccessRequest, bool]:
    locked_workspace = SandboxWorkspace.query.filter_by(
        id=workspace.id,
        owner_user_id=workspace.owner_user_id,
    ).filter(
        SandboxWorkspace.archived_at.is_(None),
        SandboxWorkspace.deleted_at.is_(None),
    ).with_for_update().first()
    if not locked_workspace:
        raise LookupError("Рабочее пространство закрыто.")
    workspace = locked_workspace
    role = staff_role(requester)
    if not role:
        raise CollaborationInputError("Запросить доступ может только уполномоченный сотрудник.")
    if not staff_can_view(requester, workspace):
        raise LookupError("Нет действующей связи с учеником.")
    existing_session = active_access_session(workspace, requester)
    if existing_session:
        return existing_session.access_request, False
    pending = SandboxWorkspaceAccessRequest.query.filter_by(
        workspace_id=workspace.id,
        requester_user_id=requester.id,
        status="pending",
    ).order_by(SandboxWorkspaceAccessRequest.requested_at.desc()).first()
    if pending:
        return pending, False
    text = " ".join(str(message or "").split()).strip()[:500]
    row = SandboxWorkspaceAccessRequest(
        id=str(uuid4()),
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        requester_user_id=requester.id,
        requester_role=role,
        status="pending",
        message=text or None,
        requested_at=moscow_now(),
    )
    db.session.add(row)
    _audit(workspace, requester.id, "access_requested", metadata={"role": role})
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        pending = SandboxWorkspaceAccessRequest.query.filter_by(
            workspace_id=workspace.id, requester_user_id=requester.id, status="pending",
        ).order_by(SandboxWorkspaceAccessRequest.requested_at.desc()).first()
        if pending:
            return pending, False
        session = active_access_session(workspace, requester)
        if session:
            return session.access_request, False
        raise
    return row, True


def resolve_access_request(workspace: SandboxWorkspace, owner_user_id: int, request_id: str, decision: str) -> tuple[SandboxWorkspaceAccessRequest, SandboxWorkspaceCollaborationSession | None]:
    if int(workspace.owner_user_id) != int(owner_user_id):
        raise LookupError("Запрос не найден.")
    if decision not in {"accept", "reject"}:
        raise CollaborationInputError("Выберите разрешение или отказ.")
    request_row = SandboxWorkspaceAccessRequest.query.filter_by(
        id=str(request_id),
        workspace_id=workspace.id,
        owner_user_id=owner_user_id,
        status="pending",
    ).first()
    if not request_row:
        raise LookupError("Запрос больше не ожидает ответа.")
    requester = db.session.get(User, int(request_row.requester_user_id))
    if not requester or not staff_can_view(requester, workspace):
        request_row.status = "expired"
        request_row.resolved_at = moscow_now()
        _audit(workspace, owner_user_id, "access_request_expired", metadata={"request_id": request_row.id})
        db.session.commit()
        raise CollaborationInputError("Связь сотрудника с учеником больше не активна.")

    current_session = SandboxWorkspaceCollaborationSession.query.filter_by(
        workspace_id=workspace.id,
        participant_user_id=requester.id,
        status="active",
    ).first()
    if current_session:
        if not _is_expired(current_session.expires_at):
            raise CollaborationInputError("У сотрудника уже есть активная сессия в этом пространстве.")
        current_session.status = "expired"
        current_session.closed_at = moscow_now()
        _audit(workspace, owner_user_id, "session_expired", session_id=current_session.id)

    now = moscow_now()
    request_row.resolved_at = now
    if decision == "reject":
        request_row.status = "rejected"
        _audit(workspace, owner_user_id, "access_rejected", metadata={"request_id": request_row.id})
        db.session.commit()
        return request_row, None

    request_row.status = "accepted"
    request_row.expires_at = now + COLLABORATION_TTL
    session = SandboxWorkspaceCollaborationSession(
        id=str(uuid4()),
        workspace_id=workspace.id,
        owner_user_id=owner_user_id,
        participant_user_id=requester.id,
        access_request_id=request_row.id,
        participant_role=request_row.requester_role,
        status="active",
        accepted_at=now,
        expires_at=now + COLLABORATION_TTL,
    )
    db.session.add(session)
    _audit(workspace, owner_user_id, "access_accepted", session_id=session.id, metadata={"request_id": request_row.id})
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        active = SandboxWorkspaceCollaborationSession.query.filter_by(
            workspace_id=workspace.id, participant_user_id=requester.id, status="active",
        ).first()
        if active and active.access_request_id == str(request_id):
            accepted = SandboxWorkspaceAccessRequest.query.filter_by(id=str(request_id)).first()
            if accepted:
                return accepted, active
        raise CollaborationInputError("Для этого сотрудника уже открыта активная сессия.")
    return request_row, session


def end_collaboration_session(session: SandboxWorkspaceCollaborationSession, actor_user_id: int, *, revoked: bool = False) -> None:
    if session.status != "active":
        return
    now = moscow_now()
    session.status = "revoked" if revoked else "closed"
    session.closed_at = now
    if revoked:
        session.revoked_at = now
    _audit(
        session.workspace,
        actor_user_id,
        "access_revoked" if revoked else "session_closed",
        session_id=session.id,
        metadata={"participant_user_id": int(session.participant_user_id)},
    )
    db.session.commit()


def owner_collaboration_state(workspace: SandboxWorkspace) -> dict:
    requests = SandboxWorkspaceAccessRequest.query.filter_by(
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        status="pending",
    ).order_by(SandboxWorkspaceAccessRequest.requested_at.asc()).all()
    sessions = SandboxWorkspaceCollaborationSession.query.filter_by(
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        status="active",
    ).order_by(SandboxWorkspaceCollaborationSession.accepted_at.desc()).all()
    current = moscow_now()
    active_rows = []
    for item in sessions:
        user = db.session.get(User, item.participant_user_id)
        if _is_expired(item.expires_at, current) or not user or not staff_can_view(user, workspace):
            item.status = "expired" if _is_expired(item.expires_at, current) else "closed"
            item.closed_at = current
            if user and not staff_can_view(user, workspace):
                item.revoked_at = current
                _audit(workspace, workspace.owner_user_id, "relationship_revoked", session_id=item.id)
            continue
        active_rows.append(item)
    if len(active_rows) != len(sessions):
        db.session.commit()
    return {
        "requests": [{
            "id": row.id,
            "name": (row.requester.username or row.requester.get_role_display()) if row.requester else "Сотрудник",
            "role": row.requester_role,
            "message": row.message or "",
            "requested_at": row.requested_at.isoformat() if row.requested_at else None,
        } for row in requests],
        "participants": [{
            "session_id": row.id,
            "user_id": row.participant_user_id,
            "name": (row.participant.username or row.participant.get_role_display()) if row.participant else "Сотрудник",
            "role": row.participant_role,
            "expires_at": row.expires_at.isoformat() if row.expires_at else None,
        } for row in active_rows],
    }


def staff_active_sessions(user: User) -> list[dict]:
    role = staff_role(user)
    if not role:
        return []
    rows = SandboxWorkspaceCollaborationSession.query.filter_by(
        participant_user_id=user.id,
        status="active",
    ).order_by(SandboxWorkspaceCollaborationSession.accepted_at.desc()).all()
    result = []
    for row in rows:
        workspace = row.workspace
        if not workspace or not staff_can_view(user, workspace) or _is_expired(row.expires_at):
            if workspace:
                row.status = "expired" if _is_expired(row.expires_at) else "closed"
                row.closed_at = moscow_now()
                _audit(workspace, user.id, "relationship_revoked", session_id=row.id)
            continue
        result.append({
            "session_id": row.id,
            "workspace_id": workspace.id,
            "workspace_name": workspace.name,
            "owner_user_id": workspace.owner_user_id,
            "expires_at": row.expires_at.isoformat(),
            "href": f"/sandbox/shared/{workspace.id}?session_id={row.id}",
        })
    if len(result) != len(rows):
        db.session.commit()
    return result


def authorized_workspace_user_ids(workspace: SandboxWorkspace) -> list[int]:
    ids = {int(workspace.owner_user_id)}
    rows = SandboxWorkspaceCollaborationSession.query.filter_by(
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        status="active",
    ).all()
    for row in rows:
        user = db.session.get(User, row.participant_user_id)
        if not _is_expired(row.expires_at) and user and staff_can_view(user, workspace):
            ids.add(int(row.participant_user_id))
    return sorted(ids)

