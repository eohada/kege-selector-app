from __future__ import annotations


def register_sandbox_workspace_socket(socketio) -> None:
    from flask import request
    from flask_login import current_user
    from flask_socketio import join_room

    @socketio.on("connect", namespace="/sandbox-workspace")
    def _connect():
        if not getattr(current_user, "is_authenticated", False):
            return False
        join_room(f"sandbox-user:{int(current_user.id)}")
        return True

    @socketio.on("join_workspace", namespace="/sandbox-workspace")
    def _join_workspace(payload):
        if not getattr(current_user, "is_authenticated", False) or not isinstance(payload, dict):
            return {"success": False}
        try:
            user_id = int(current_user.id)
        except (TypeError, ValueError):
            return {"success": False}
        try:
            workspace_id = int(payload.get("workspace_id"))
        except (TypeError, ValueError):
            return {"success": False}
        # Socket.IO contexts can outlive the HTTP request that revoked consent.
        # Discard their ORM identity map before this authorization check so a
        # cached active session cannot grant stale editor capability.
        from app.models import db
        from core.db_models import User

        db.session.remove()
        user = db.session.get(User, user_id)
        if not user:
            return {"success": False}
        from app.sandbox.collaboration_service import resolve_workspace_capability
        from app.sandbox.models import SandboxWorkspace

        workspace = SandboxWorkspace.query.filter_by(id=workspace_id).filter(
            SandboxWorkspace.deleted_at.is_(None),
            SandboxWorkspace.archived_at.is_(None),
        ).first()
        capability = resolve_workspace_capability(workspace, user) if workspace else None
        if capability not in {"owner", "editor"}:
            return {"success": False, "error": "Нет действующего доступа к совместной работе."}
        # No shared room is retained: updates are emitted to per-user rooms
        # only after a fresh relationship and session check on the server.
        return {"success": True, "workspace_id": workspace_id, "role": capability, "sid": request.sid}

