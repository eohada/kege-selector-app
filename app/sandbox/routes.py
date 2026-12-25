from __future__ import annotations

import base64
import binascii
import json
import mimetypes
import os
import re
import time
import uuid
from datetime import timedelta
from html import unescape
from io import BytesIO

from flask import Blueprint, abort, current_app, flash, jsonify, make_response, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from app.models import db, moscow_now
from app.limiter import limiter
from app.sandbox.models import SandboxWorkspace, SandboxWorkspaceAsset, SandboxSkillTaskBinding
from app.sandbox.models import (
    SandboxWorkspaceAccessRequest,
    SandboxWorkspaceCollaborationSession,
    SandboxWorkspaceOperation,
)
from app.sandbox.collaboration_service import (
    CollaborationInputError,
    active_access_session,
    audit_workspace_view,
    authorized_workspace_user_ids,
    create_access_request,
    end_collaboration_session,
    _audit,
    owner_collaboration_state,
    resolve_access_request,
    resolve_workspace_capability,
    staff_can_view,
    staff_active_sessions,
    staff_can_view,
    staff_role,
)
from app.sandbox.practice_service import (
    PracticeInputError,
    advance_session,
    checker_is_available,
    create_verified_binding,
    get_session,
    history_for_user,
    list_skill_catalog,
    present_task,
    start_or_resume_session,
    submit_answer,
    task_fingerprint,
)
from app.sandbox.python_runner import normalize_leading_tabs_to_spaces, run_python_sandbox
from app.python_sandbox_client import PythonSandboxUnavailable, run_python_code
from app.lessons.whiteboard_service import (
    WhiteboardOperationError,
    boostudy_export,
    excalidraw_export,
    import_boostudy_payload,
    import_excalidraw_payload,
    normalize_document,
    normalize_import_pages,
)
from app.sandbox.workspace_service import (
    SandboxDocumentConflict,
    SandboxInputError,
    create_workspace,
    duplicate_workspace,
    is_allowed_workspace_page_id,
    load_page_state,
    persist_document_operations,
    rename_workspace,
    save_page_state,
)
from app.storage.s3_service import storage
sandbox_bp = Blueprint("personal_sandbox", __name__)


def _require_skill_curator() -> None:
    if not (current_user.is_admin() or current_user.is_creator()):
        abort(403)

_ASSET_MAX_BYTES = 20 * 1024 * 1024
_WORKSPACE_ASSET_MAX_BYTES = 100 * 1024 * 1024
_PREVIEW_MIN_INTERVAL = timedelta(seconds=20)
_PREVIEW_MAX_BYTES = 256 * 1024
_ALLOWED_ASSET_MIMES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml", "application/pdf"}
_SVG_TAGS = {"svg", "g", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan", "defs", "linearGradient", "radialGradient", "stop", "clipPath", "mask"}
_SVG_ATTRS = {
    "xmlns", "viewBox", "width", "height", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry",
    "d", "points", "fill", "fill-opacity", "fill-rule", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin",
    "stroke-opacity", "opacity", "transform", "id", "offset", "stop-color", "stop-opacity", "gradientUnits", "gradientTransform",
    "clip-path", "mask", "font-family", "font-size", "font-weight", "text-anchor",
}


def _safe_svg(raw: bytes) -> bytes:
    import xml.etree.ElementTree as element_tree

    try:
        root = element_tree.fromstring(raw)
    except element_tree.ParseError as error:
        raise WhiteboardOperationError("SVG-файл повреждён.") from error

    def local_name(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    if local_name(root.tag) != "svg":
        raise WhiteboardOperationError("Ожидается SVG-документ.")
    for parent in root.iter():
        for child in list(parent):
            if local_name(child.tag) not in _SVG_TAGS:
                parent.remove(child)
                continue
            for key in list(child.attrib):
                name = local_name(key)
                value = child.attrib[key]
                if name not in _SVG_ATTRS or name.lower().startswith("on"):
                    del child.attrib[key]
                elif "url(" in value.lower() and not re.fullmatch(r"url\(#[A-Za-z0-9_.:-]{1,80}\)", value.strip(), re.IGNORECASE):
                    del child.attrib[key]
                elif re.search(r"(?:javascript:|data:|https?:|file:)", value, re.IGNORECASE):
                    del child.attrib[key]
    for key in list(root.attrib):
        name = local_name(key)
        value = root.attrib[key]
        if name not in _SVG_ATTRS or name.lower().startswith("on") or re.search(r"(?:javascript:|data:|https?:|file:)", value, re.IGNORECASE):
            del root.attrib[key]
    root.set("xmlns", "http://www.w3.org/2000/svg")
    return element_tree.tostring(root, encoding="utf-8", xml_declaration=True)


def _asset_mime(filename: str, declared: str, raw: bytes) -> str:
    declared = (declared or "").lower().split(";", 1)[0].strip()
    guessed = mimetypes.guess_type(filename)[0]
    if raw.startswith(b"%PDF-"):
        mime = "application/pdf"
    elif raw.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif raw.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif raw[:6] in {b"GIF87a", b"GIF89a"}:
        mime = "image/gif"
    elif raw.startswith(b"RIFF") and raw[8:12] == b"WEBP":
        mime = "image/webp"
    elif declared == "image/svg+xml" or guessed == "image/svg+xml":
        mime = "image/svg+xml"
    else:
        mime = None
    if mime not in _ALLOWED_ASSET_MIMES:
        raise WhiteboardOperationError("Поддерживаются изображения PNG, JPEG, GIF, WebP, SVG и PDF.")
    if mime.startswith("image/") and mime != "image/svg+xml" and not raw:
        raise WhiteboardOperationError("Файл изображения пуст.")
    return mime


def _store_workspace_asset(workspace: SandboxWorkspace, raw: bytes, filename: str, mime_type: str) -> tuple[SandboxWorkspaceAsset, str]:
    if not raw or len(raw) > _ASSET_MAX_BYTES:
        raise WhiteboardOperationError("Файл должен быть не пустым и не превышать 20 МБ.")
    locked_workspace = SandboxWorkspace.query.filter_by(
        id=workspace.id,
        owner_user_id=workspace.owner_user_id,
    ).filter(
        SandboxWorkspace.archived_at.is_(None),
        SandboxWorkspace.deleted_at.is_(None),
    ).with_for_update().first()
    if not locked_workspace:
        raise WhiteboardOperationError("Рабочее пространство уже закрыто для изменений.")
    current_bytes = db.session.query(db.func.coalesce(db.func.sum(SandboxWorkspaceAsset.byte_size), 0)).filter_by(workspace_id=workspace.id).scalar() or 0
    if int(current_bytes) + len(raw) > _WORKSPACE_ASSET_MAX_BYTES:
        raise WhiteboardOperationError("В этом пространстве достигнут лимит материалов 100 МБ.")
    safe_name = secure_filename(filename or "material") or "material"
    extension = os.path.splitext(safe_name)[1].lower()[:12]
    asset_id = str(uuid.uuid4())
    storage_key = storage.upload_file(
        FileStorage(stream=BytesIO(raw), filename=f"{asset_id}{extension}", content_type=mime_type),
        folder=f"sandbox/{workspace.id}",
        filename=f"{asset_id}{extension}",
    )
    asset = SandboxWorkspaceAsset(
        id=asset_id,
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        storage_key=storage_key,
        original_name=(filename or "Материал").replace("\x00", "")[:240],
        mime_type=mime_type,
        byte_size=len(raw),
        created_by_user_id=int(current_user.id),
    )
    db.session.add(asset)
    return asset, storage_key


def _read_workspace_asset(asset: SandboxWorkspaceAsset) -> bytes:
    key = asset.storage_key or ""
    if key.startswith("gdrive://"):
        stream, _mime_type, _filename = storage.download_google_drive_file(key.removeprefix("gdrive://"))
        raw = stream.read(_ASSET_MAX_BYTES + 1)
    elif key.startswith("s3://"):
        if not storage.use_s3 or not storage.client:
            raise RuntimeError("S3 storage is not configured.")
        bucket, object_key = key[5:].split("/", 1)
        response = storage.client.get_object(Bucket=bucket, Key=object_key)
        raw = response["Body"].read(_ASSET_MAX_BYTES + 1)
    else:
        if not storage.local_upload_dir:
            raise RuntimeError("Local storage is not configured.")
        root = os.path.realpath(storage.local_upload_dir)
        path = os.path.realpath(os.path.join(root, key.replace("/", os.sep)))
        if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
            raise FileNotFoundError("Sandbox asset does not exist.")
        with open(path, "rb") as source:
            raw = source.read(_ASSET_MAX_BYTES + 1)
    if len(raw) > _ASSET_MAX_BYTES or len(raw) != int(asset.byte_size):
        raise RuntimeError("Stored asset size does not match its metadata.")
    return raw


def _is_staff_workspace_user(user) -> bool:
    if not user or not getattr(user, "is_authenticated", False):
        return False
    role = (getattr(user, "role", "") or "").lower()
    if role in {"teacher", "tutor", "admin", "chief_admin", "creator"}:
        return True
    for method_name in ("is_creator", "is_tutor", "is_admin", "is_chief_admin"):
        method = getattr(user, method_name, None)
        if callable(method) and method():
            return True
    return False


def _require_student() -> int:
    if not current_user.is_authenticated or not current_user.is_student() or current_user.is_parent():
        abort(403)
    return int(current_user.id)


def _require_workspace_owner() -> int:
    if not current_user.is_authenticated:
        abort(403)
    if _is_staff_workspace_user(current_user):
        return int(current_user.id)
    if current_user.is_student() and not current_user.is_parent():
        return int(current_user.id)
    abort(403)


_ALLOWED_WORKSPACE_COLORS = {"indigo", "emerald", "amber", "rose", "sky", "violet"}


def _extract_workspace_meta(workspace: SandboxWorkspace) -> dict:
    state = workspace.document_state if isinstance(workspace.document_state, dict) else {}
    raw = state.get("workspace_meta") if isinstance(state.get("workspace_meta"), dict) else {}
    color = str(raw.get("color") or "indigo").strip().lower()
    if color not in _ALLOWED_WORKSPACE_COLORS:
        color = "indigo"
    return {
        "folder": " ".join(str(raw.get("folder") or "").split()).strip()[:60],
        "subject": " ".join(str(raw.get("subject") or "").split()).strip()[:40],
        "is_pinned": bool(raw.get("is_pinned", False)),
        "is_template": bool(raw.get("is_template", False)),
        "reminder_text": str(raw.get("reminder_text") or "").strip()[:300],
        "reminder_due_at": str(raw.get("reminder_due_at") or "").strip()[:32],
        "reminder_sent_at": str(raw.get("reminder_sent_at") or "").strip()[:32],
        "reminder_sent_key": str(raw.get("reminder_sent_key") or "").strip()[:160],
        "color": color,
        "linked_lesson_id": raw.get("linked_lesson_id") if isinstance(raw.get("linked_lesson_id"), int) else None,
        "linked_lesson_title": str(raw.get("linked_lesson_title") or "").strip()[:160],
    }


def _apply_workspace_meta(workspace: SandboxWorkspace, updates: dict) -> dict:
    from sqlalchemy.orm.attributes import flag_modified

    state = dict(workspace.document_state) if isinstance(workspace.document_state, dict) else {}
    meta = _extract_workspace_meta(workspace)
    if "folder" in updates:
        meta["folder"] = " ".join(str(updates.get("folder") or "").split()).strip()[:60]
    if "subject" in updates:
        meta["subject"] = " ".join(str(updates.get("subject") or "").split()).strip()[:40]
    if "is_pinned" in updates:
        meta["is_pinned"] = bool(updates.get("is_pinned"))
    if "is_template" in updates:
        meta["is_template"] = bool(updates.get("is_template"))
    if "reminder_text" in updates:
        meta["reminder_text"] = str(updates.get("reminder_text") or "").strip()[:300]
    if "reminder_due_at" in updates:
        new_due = str(updates.get("reminder_due_at") or "").strip()[:32]
        if new_due != meta.get("reminder_due_at"):
            meta["reminder_sent_at"] = ""
            meta["reminder_sent_key"] = ""
        meta["reminder_due_at"] = new_due
    if "color" in updates:
        c = str(updates.get("color") or "indigo").strip().lower()
        meta["color"] = c if c in _ALLOWED_WORKSPACE_COLORS else "indigo"
    if "linked_lesson_id" in updates:
        val = updates.get("linked_lesson_id")
        meta["linked_lesson_id"] = int(val) if val else None
    if "linked_lesson_title" in updates:
        meta["linked_lesson_title"] = str(updates.get("linked_lesson_title") or "").strip()[:160]
    state["workspace_meta"] = meta
    workspace.document_state = state
    flag_modified(workspace, "document_state")
    return meta


def _count_python_files(workspace: SandboxWorkspace) -> int:
    count = 0
    seen: set[str] = set()
    try:
        for ps in (workspace.page_states or []):
            st = ps.state if isinstance(ps.state, dict) else {}
            candidates = []
            editor = st.get("editor")
            if isinstance(editor, dict) and isinstance(editor.get("files"), dict):
                candidates.append(editor["files"])
            for legacy_key in ("files", "virtual_fs", "vfs"):
                legacy_val = st.get(legacy_key)
                if isinstance(legacy_val, dict):
                    candidates.append(legacy_val)
            for vfs in candidates:
                for fname, content in vfs.items():
                    if str(fname).endswith(".py") and str(content or "").strip():
                        seen.add(f"{ps.page_id}:{fname}")
            if isinstance(st.get("code"), str) and st["code"].strip() and f"{ps.page_id}:main.py" not in seen:
                seen.add(f"{ps.page_id}:main.py")
        count = len(seen)
    except Exception:
        count = 0
    return count


def _accessible_lessons_for_staff(user, limit: int = 80, include_test: bool = False):
    from app.models import Lesson, Student
    from sqlalchemy.orm import joinedload
    from app.sandbox.workspace_reminders import (
        is_demo_or_test_lesson,
        format_lesson_option,
        resolve_user_tz_name,
    )

    if not _is_staff_workspace_user(user):
        return []
    query = Lesson.query.options(joinedload(Lesson.student).joinedload(Student.user))
    role = (getattr(user, "role", "") or "").lower()
    is_admin_or_creator = role in {"admin", "chief_admin", "creator"} or (
        callable(getattr(user, "is_creator", None)) and user.is_creator()
    ) or (
        callable(getattr(user, "is_admin", None)) and user.is_admin()
    )
    if not is_admin_or_creator:
        try:
            from core.access_control import get_user_scope
            scope = get_user_scope(user)
            if not scope.get("can_see_all", False):
                student_ids = scope.get("student_ids") or []
                if student_ids:
                    query = query.filter(Lesson.student_id.in_(student_ids))
                else:
                    return []
        except Exception:
            return []
    raw_lessons = query.order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).limit(limit * 2).all()
    tz_name = resolve_user_tz_name(getattr(user, "id", None))
    items = []
    for lesson in raw_lessons:
        if not include_test and is_demo_or_test_lesson(lesson):
            continue
        items.append(format_lesson_option(lesson, tz_name))
        if len(items) >= limit:
            break
    return items


def _owned_workspace(workspace_id: int, *, include_deleted: bool = False) -> SandboxWorkspace:
    query = SandboxWorkspace.query.filter_by(id=int(workspace_id), owner_user_id=_require_workspace_owner())
    if not include_deleted:
        query = query.filter(SandboxWorkspace.deleted_at.is_(None))
    return query.first_or_404()


def _accessible_workspace(workspace_id: int):
    item = SandboxWorkspace.query.filter_by(id=int(workspace_id)).filter(
        SandboxWorkspace.deleted_at.is_(None),
        SandboxWorkspace.archived_at.is_(None),
    ).first_or_404()
    capability = resolve_workspace_capability(item, current_user)
    if capability is None:
        abort(404)
    return item, capability


def _require_workspace_editor(workspace: SandboxWorkspace, capability: str) -> None:
    locked_workspace = SandboxWorkspace.query.filter_by(
        id=workspace.id,
        owner_user_id=workspace.owner_user_id,
    ).filter(
        SandboxWorkspace.archived_at.is_(None),
        SandboxWorkspace.deleted_at.is_(None),
    ).with_for_update().first()
    if not locked_workspace:
        abort(404)
    if capability == "owner" and int(current_user.id) == int(workspace.owner_user_id):
        return
    if capability != "editor":
        abort(403)
    # Serialize a staff mutation with revocation. If revocation commits first,
    # this locking query sees the closed session; otherwise the mutation commits
    # before the revocation can take effect.
    session = SandboxWorkspaceCollaborationSession.query.filter_by(
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        participant_user_id=current_user.id,
        status="active",
    ).with_for_update().first()
    checked = active_access_session(workspace, current_user)
    if not session or not checked or checked.id != session.id or not staff_can_view(current_user, workspace):
        abort(403)


def _audit_editor_change(workspace: SandboxWorkspace, capability: str, action: str, metadata: dict | None = None) -> None:
    if capability != "editor":
        return
    session = active_access_session(workspace, current_user)
    _audit(workspace, current_user.id, action, session_id=session.id if session else None, metadata=metadata)
    db.session.commit()


def _emit_sandbox_user_event(user_ids, event: str, payload: dict) -> None:
    socketio = getattr(current_app, "socketio", None)
    if not socketio:
        return
    for user_id in sorted({int(value) for value in user_ids if value is not None}):
        socketio.emit(event, payload, namespace="/sandbox-workspace", to=f"sandbox-user:{user_id}")


def _close_workspace_sessions(workspace: SandboxWorkspace, reason: str) -> list[int]:
    sessions = SandboxWorkspaceCollaborationSession.query.filter_by(
        workspace_id=workspace.id,
        owner_user_id=workspace.owner_user_id,
        status="active",
    ).all()
    from app.sandbox.collaboration_service import _audit

    now = moscow_now()
    participant_ids = []
    for session in sessions:
        session.status = "closed"
        session.closed_at = now
        participant_ids.append(int(session.participant_user_id))
        _audit(workspace, current_user.id, "workspace_closed", session_id=session.id, metadata={"reason": reason})
    for access_request in SandboxWorkspaceAccessRequest.query.filter_by(
        workspace_id=workspace.id,
        status="pending",
    ).all():
        access_request.status = "expired"
        access_request.resolved_at = now
    return participant_ids


def _api_error(message: str, status: int):
    return jsonify({"success": False, "error": message}), status


@sandbox_bp.get("/sandbox")
@login_required
def catalog():
    from app.sandbox.models import SandboxWorkspaceFolder
    from app.sandbox.workspace_reminders import resolve_user_tz_name, format_dt_in_tz

    owner_id = _require_workspace_owner()
    is_staff = _is_staff_workspace_user(current_user)
    tz_name = resolve_user_tz_name(owner_id)
    view = request.args.get("view", "active")
    if view == "archived":
        view = "templates"
    if view not in {"active", "templates", "trash"}:
        view = "active"
    folder_filter = " ".join(request.args.get("folder", "").split()).strip()[:60]
    search = " ".join(request.args.get("q", "").split())[:100]

    base_q = SandboxWorkspace.query.filter_by(owner_user_id=owner_id)
    if view == "trash":
        query = base_q.filter(SandboxWorkspace.deleted_at.is_not(None))
    else:
        query = base_q.filter(SandboxWorkspace.deleted_at.is_(None), SandboxWorkspace.archived_at.is_(None))
    if search:
        query = query.filter(SandboxWorkspace.name.ilike(f"%{search}%"))
    raw_workspaces = query.order_by(SandboxWorkspace.updated_at.desc(), SandboxWorkspace.id.desc()).all()

    raw_meta_map = {ws.id: _extract_workspace_meta(ws) for ws in raw_workspaces}
    if view == "templates":
        all_workspaces = [ws for ws in raw_workspaces if raw_meta_map[ws.id]["is_template"]]
    elif view == "active":
        all_workspaces = [ws for ws in raw_workspaces if not raw_meta_map[ws.id]["is_template"]]
    else:
        all_workspaces = raw_workspaces

    # Sort pinned workspaces first, keeping updated_at desc within each group
    all_workspaces.sort(key=lambda ws: (0 if raw_meta_map[ws.id]["is_pinned"] else 1))
    meta_map = {ws.id: raw_meta_map[ws.id] for ws in all_workspaces}

    # Load persisted empty/named folders + any implicit folder names from workspace_meta
    try:
        db_folders = (
            SandboxWorkspaceFolder.query.filter_by(owner_user_id=owner_id)
            .order_by(SandboxWorkspaceFolder.name.asc())
            .all()
        )
    except Exception:
        db.session.rollback()
        db_folders = []
    folder_records = {f.name.lower(): f for f in db_folders}
    folder_colors: dict[str, str] = {f.name: (f.color if f.color in _ALLOWED_WORKSPACE_COLORS else "indigo") for f in db_folders}
    folder_ids: dict[str, int] = {f.name: int(f.id) for f in db_folders}
    folder_counts: dict[str, int] = {f.name: 0 for f in db_folders}
    ungrouped_count = 0
    for ws in all_workspaces:
        f_name = meta_map[ws.id]["folder"]
        if f_name:
            if f_name.lower() in folder_records:
                canon = folder_records[f_name.lower()].name
                folder_counts[canon] = folder_counts.get(canon, 0) + 1
            else:
                folder_counts[f_name] = folder_counts.get(f_name, 0) + 1
                folder_colors.setdefault(f_name, meta_map[ws.id]["color"])
        else:
            ungrouped_count += 1
    folders = sorted(folder_counts.keys(), key=lambda x: x.lower())

    if folder_filter == "__none__":
        workspaces = [ws for ws in all_workspaces if not meta_map[ws.id]["folder"]]
    elif folder_filter:
        workspaces = [ws for ws in all_workspaces if meta_map[ws.id]["folder"].lower() == folder_filter.lower()]
    else:
        workspaces = all_workspaces

    reminders_count = sum(1 for ws in all_workspaces if meta_map[ws.id]["reminder_text"])
    reminder_labels = {
        ws.id: format_dt_in_tz(meta_map[ws.id]["reminder_due_at"], tz_name)
        for ws in workspaces
        if meta_map[ws.id]["reminder_due_at"]
    }
    python_file_counts = {ws.id: _count_python_files(ws) for ws in workspaces}
    trash_count = base_q.filter(SandboxWorkspace.deleted_at.is_not(None)).count()

    return render_template(
        "sandbox/workspaces.html",
        workspaces=workspaces,
        all_count=len(all_workspaces),
        trash_count=trash_count,
        view=view,
        search=search,
        folder_filter=folder_filter,
        folders=folders,
        folder_counts=folder_counts,
        folder_colors=folder_colors,
        folder_ids=folder_ids,
        ungrouped_count=ungrouped_count,
        meta_map=meta_map,
        reminder_labels=reminder_labels,
        reminders_count=reminders_count,
        python_file_counts=python_file_counts,
        user_tz_name=tz_name,
        is_staff_workspaces=is_staff,
        available_lessons=[],
        page_counts={
            workspace.id: len((workspace.document_state or {}).get("pages") or [])
            for workspace in workspaces
        },
    )


@sandbox_bp.get("/sandbox/api/lessons")
@login_required
def api_lessons():
    if not _is_staff_workspace_user(current_user):
        return jsonify({"success": False, "error": "forbidden"}), 403
    q = " ".join(str(request.args.get("q") or "").split()).strip().lower()[:100]
    limit = min(max(request.args.get("limit", type=int) or 40, 1), 100)
    include_test = request.args.get("scope") == "test"
    lessons = _accessible_lessons_for_staff(current_user, limit=limit * 2, include_test=include_test)
    if q:
        lessons = [item for item in lessons if q in item.get("search_text", "")]
    return jsonify({"success": True, "lessons": lessons[:limit]})


@sandbox_bp.post("/sandbox/folders")
@login_required
def create_folder():
    from app.sandbox.models import SandboxWorkspaceFolder

    owner_id = _require_workspace_owner()
    name = " ".join(str(request.form.get("name") or "").split()).strip()[:60]
    color = str(request.form.get("color") or "indigo").strip().lower()
    if color not in _ALLOWED_WORKSPACE_COLORS:
        color = "indigo"
    if not name:
        flash("Укажите название папки.", "error")
        return redirect(url_for("personal_sandbox.catalog"))
    existing = SandboxWorkspaceFolder.query.filter_by(owner_user_id=owner_id, name=name).first()
    if existing:
        existing.color = color
        db.session.commit()
        flash(f"Папка «{name}» обновлена.", "success")
        return redirect(url_for("personal_sandbox.catalog", folder=name))
    folder = SandboxWorkspaceFolder(owner_user_id=owner_id, name=name, color=color)
    db.session.add(folder)
    db.session.commit()
    flash(f"Папка «{name}» создана.", "success")
    return redirect(url_for("personal_sandbox.catalog", folder=name))


@sandbox_bp.post("/sandbox/folders/<int:folder_id>/rename")
@login_required
def rename_folder(folder_id: int):
    from app.sandbox.models import SandboxWorkspaceFolder

    owner_id = _require_workspace_owner()
    folder = SandboxWorkspaceFolder.query.filter_by(id=int(folder_id), owner_user_id=owner_id).first_or_404()
    new_name = " ".join(str(request.form.get("name") or "").split()).strip()[:60]
    color = str(request.form.get("color") or folder.color or "indigo").strip().lower()
    if color not in _ALLOWED_WORKSPACE_COLORS:
        color = "indigo"
    if not new_name:
        flash("Укажите новое название папки.", "error")
        return redirect(url_for("personal_sandbox.catalog"))
    old_name = folder.name
    folder.name = new_name
    folder.color = color
    folder.updated_at = moscow_now()
    if old_name != new_name:
        for ws in SandboxWorkspace.query.filter_by(owner_user_id=owner_id).all():
            meta = _extract_workspace_meta(ws)
            if meta["folder"].lower() == old_name.lower():
                _apply_workspace_meta(ws, {"folder": new_name})
    db.session.commit()
    flash(f"Папка переименована в «{new_name}».", "success")
    return redirect(url_for("personal_sandbox.catalog", folder=new_name))


@sandbox_bp.post("/sandbox/folders/<int:folder_id>/delete")
@login_required
def delete_folder(folder_id: int):
    from app.sandbox.models import SandboxWorkspaceFolder

    owner_id = _require_workspace_owner()
    folder = SandboxWorkspaceFolder.query.filter_by(id=int(folder_id), owner_user_id=owner_id).first_or_404()
    old_name = folder.name
    for ws in SandboxWorkspace.query.filter_by(owner_user_id=owner_id).all():
        meta = _extract_workspace_meta(ws)
        if meta["folder"].lower() == old_name.lower():
            _apply_workspace_meta(ws, {"folder": ""})
    db.session.delete(folder)
    db.session.commit()
    flash(f"Папка «{old_name}» удалена. Пространства перенесены в «Без папки».", "success")
    return redirect(url_for("personal_sandbox.catalog"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/toggle-pin")
@login_required
def toggle_pin(workspace_id: int):
    item = _owned_workspace(workspace_id)
    meta = _extract_workspace_meta(item)
    new_val = not meta["is_pinned"]
    _apply_workspace_meta(item, {"is_pinned": new_val})
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json":
        return jsonify({"success": True, "workspace_id": item.id, "is_pinned": new_val})
    flash("Пространство закреплено." if new_val else "Пространство откреплено.", "success")
    return redirect(request.referrer or url_for("personal_sandbox.catalog"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/toggle-template")
@login_required
def toggle_template(workspace_id: int):
    item = _owned_workspace(workspace_id)
    meta = _extract_workspace_meta(item)
    new_val = not meta["is_template"]
    _apply_workspace_meta(item, {"is_template": new_val})
    db.session.commit()
    if request.headers.get("X-Requested-With") == "fetch" or request.accept_mimetypes.best == "application/json":
        return jsonify({"success": True, "workspace_id": item.id, "is_template": new_val})
    flash("Сохранено в «Шаблоны»." if new_val else "Убрано из шаблонов.", "success")
    return redirect(url_for("personal_sandbox.catalog", view="templates" if new_val else "active"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/move-folder")
@login_required
def move_folder(workspace_id: int):
    item = _owned_workspace(workspace_id)
    target_folder = " ".join(str(request.form.get("folder") or "").split()).strip()[:60]
    _apply_workspace_meta(item, {"folder": target_folder})
    db.session.commit()
    flash(f"Перемещено в папку «{target_folder}»." if target_folder else "Перемещено в «Без папки».", "success")
    return redirect(request.referrer or url_for("personal_sandbox.catalog"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/create-from-template")
@login_required
def create_from_template(workspace_id: int):
    owner_id = _require_workspace_owner()
    source = _owned_workspace(workspace_id)
    clone = duplicate_workspace(source, owner_id)
    meta = _extract_workspace_meta(source)
    _apply_workspace_meta(clone, {
        "folder": meta["folder"],
        "subject": meta["subject"],
        "color": meta["color"],
        "is_template": False,
        "is_pinned": False,
        "reminder_text": "",
        "reminder_due_at": "",
    })
    db.session.commit()
    flash(f"Создано пространство на базе шаблона «{source.name}».", "success")
    return redirect(url_for("personal_sandbox.workspace", workspace_id=clone.id))


@sandbox_bp.post("/sandbox/trash/empty")
@login_required
def empty_trash():
    owner_id = _require_workspace_owner()
    trashed = SandboxWorkspace.query.filter_by(owner_user_id=owner_id).filter(
        SandboxWorkspace.deleted_at.is_not(None)
    ).all()
    count = len(trashed)
    for ws in trashed:
        db.session.delete(ws)
    db.session.commit()
    flash(f"Корзина очищена (удалено пространств: {count}).", "success")
    return redirect(url_for("personal_sandbox.catalog", view="trash"))


@sandbox_bp.post("/sandbox/workspaces")
@login_required
def create():
    owner_id = _require_workspace_owner()
    try:
        workspace = create_workspace(owner_id, request.form.get("name"))
        folder = request.form.get("folder") or ""
        subject = request.form.get("subject") or ""
        reminder_text = request.form.get("reminder_text") or ""
        reminder_due_at = request.form.get("reminder_due_at") or ""
        color = request.form.get("color") or "indigo"
        is_template = request.form.get("is_template") in {"1", "true", "on"}
        if folder or subject or reminder_text or reminder_due_at or is_template or color != "indigo":
            _apply_workspace_meta(workspace, {
                "folder": folder,
                "subject": subject,
                "reminder_text": reminder_text,
                "reminder_due_at": reminder_due_at,
                "color": color,
                "is_template": is_template,
            })
            db.session.commit()
    except SandboxInputError as error:
        flash(str(error), "error")
        return redirect(url_for("personal_sandbox.catalog"))
    return redirect(url_for("personal_sandbox.workspace", workspace_id=workspace.id))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/meta")
@login_required
def update_meta(workspace_id: int):
    item = _owned_workspace(workspace_id)
    new_name = request.form.get("name")
    if new_name is not None and new_name.strip():
        try:
            rename_workspace(item, new_name)
        except SandboxInputError as error:
            flash(str(error), "error")
            return redirect(url_for("personal_sandbox.catalog"))
    _apply_workspace_meta(item, {
        "folder": request.form.get("folder", ""),
        "subject": request.form.get("subject", ""),
        "reminder_text": request.form.get("reminder_text", ""),
        "reminder_due_at": request.form.get("reminder_due_at", ""),
        "color": request.form.get("color", "indigo"),
    })
    item.updated_at = moscow_now()
    db.session.commit()
    flash("Настройки пространства сохранены.", "success")
    return redirect(request.referrer or url_for("personal_sandbox.catalog"))


@sandbox_bp.post("/sandbox/workspaces/import-from-lesson")
@login_required
def import_from_lesson():
    owner_id = _require_workspace_owner()
    if not _is_staff_workspace_user(current_user):
        abort(403)
    lesson_id = request.form.get("lesson_id", type=int)
    if not lesson_id:
        flash("Выберите урок для импорта доски.", "error")
        return redirect(url_for("personal_sandbox.catalog"))
    from app.models import Lesson
    from app.lessons.whiteboard_service import get_or_create_board, normalize_document
    from sqlalchemy.orm.attributes import flag_modified
    import copy

    allowed_ids = {l["lesson_id"] for l in _accessible_lessons_for_staff(current_user, limit=200)}
    if lesson_id not in allowed_ids:
        flash("Нет доступа к выбранному уроку.", "error")
        return redirect(url_for("personal_sandbox.catalog"))
    lesson = db.session.get(Lesson, lesson_id)
    if not lesson:
        flash("Урок не найден.", "error")
        return redirect(url_for("personal_sandbox.catalog"))

    board = get_or_create_board(lesson_id)
    doc = normalize_document(copy.deepcopy(board.document_state))
    lesson_title = (getattr(lesson, "topic", None) or "").strip() or f"Урок #{lesson.lesson_id}"
    ws_name = " ".join((request.form.get("name") or f"Доска: {lesson_title}").split()).strip()[:120]
    folder = request.form.get("folder") or ""
    color = request.form.get("color") or "sky"
    reminder_text = request.form.get("reminder_text") or ""

    ws = create_workspace(owner_id, ws_name)
    doc["workspace_meta"] = {
        "folder": " ".join(str(folder).split()).strip()[:60],
        "reminder_text": str(reminder_text).strip()[:300],
        "reminder_due_at": str(request.form.get("reminder_due_at") or "").strip()[:32],
        "color": color if color in _ALLOWED_WORKSPACE_COLORS else "sky",
        "linked_lesson_id": int(lesson.lesson_id),
        "linked_lesson_title": lesson_title[:160],
    }
    ws.document_state = doc
    ws.document_version = 1
    ws.updated_at = moscow_now()
    flag_modified(ws, "document_state")
    db.session.commit()
    flash(f"Доска из урока «{lesson_title}» сохранена в рабочие пространства.", "success")
    return redirect(url_for("personal_sandbox.catalog", folder=doc["workspace_meta"]["folder"] or None))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/export-to-lesson")
@login_required
def export_to_lesson(workspace_id: int):
    if not _is_staff_workspace_user(current_user):
        abort(403)
    item = _owned_workspace(workspace_id)
    lesson_id = request.form.get("lesson_id", type=int)
    if not lesson_id:
        flash("Выберите урок для выгрузки доски.", "error")
        return redirect(url_for("personal_sandbox.catalog"))
    from app.models import Lesson
    from app.lessons.whiteboard_service import get_or_create_board, normalize_document
    from sqlalchemy.orm.attributes import flag_modified
    import copy

    allowed_ids = {l["lesson_id"] for l in _accessible_lessons_for_staff(current_user, limit=200)}
    if lesson_id not in allowed_ids:
        flash("Нет доступа к выбранному уроку.", "error")
        return redirect(url_for("personal_sandbox.catalog"))
    lesson = db.session.get(Lesson, lesson_id)
    if not lesson:
        flash("Урок не найден.", "error")
        return redirect(url_for("personal_sandbox.catalog"))

    board = get_or_create_board(lesson_id)
    source_doc = copy.deepcopy(item.document_state) if isinstance(item.document_state, dict) else {}
    source_doc.pop("workspace_meta", None)
    board.document_state = normalize_document(source_doc)
    board.document_version = int(board.document_version or 0) + 1
    board.provider = "boostudy"
    board.updated_at = moscow_now()
    flag_modified(board, "document_state")

    lesson_title = (getattr(lesson, "topic", None) or "").strip() or f"Урок #{lesson.lesson_id}"
    _apply_workspace_meta(item, {
        "linked_lesson_id": int(lesson.lesson_id),
        "linked_lesson_title": lesson_title[:160],
    })
    item.updated_at = moscow_now()
    db.session.commit()
    flash(f"Пространство «{item.name}» выгружено на доску урока «{lesson_title}».", "success")
    return redirect(url_for("personal_sandbox.catalog"))


@sandbox_bp.get("/sandbox/workspace/<int:workspace_id>")
@login_required
def workspace(workspace_id: int):
    owner_id = _require_workspace_owner()
    is_staff = _is_staff_workspace_user(current_user)
    item = SandboxWorkspace.query.filter_by(
        id=int(workspace_id),
        owner_user_id=owner_id,
    ).filter(SandboxWorkspace.deleted_at.is_(None)).first_or_404()
    if item.archived_at:
        abort(404)
    item.last_opened_at = moscow_now()
    db.session.commit()
    # The context flag selects the shared OS shell; it does not fabricate a Lesson or join its room.
    return render_template(
        "sandbox/trainer.html",
        room_mode=False,
        homework_mode=False,
        review_mode=False,
        sandbox_mode=True,
        sandbox_is_staff=is_staff,
        sandbox_is_owner=True,
        sandbox_workspace=item,
        sandbox_workspace_id=item.id,
        sandbox_workspace_name=item.name,
        sandbox_document=item.document_state,
        sandbox_version=item.document_version,
        sandbox_initial_page_id=(item.document_state or {}).get("active_page_id"),
        sandbox_page_states={},
        lesson_id=None,
        lesson=None,
        classwork_tasks=[],
        tasks_json="[]",
        is_studio_teacher=False,
        room_os_code="",
        room_student_notes="",
        studio_state={},
        pocket_os_enabled=False,
    )


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/rename")
@login_required
def rename(workspace_id: int):
    item = _owned_workspace(workspace_id)
    try:
        rename_workspace(item, request.form.get("name"))
    except SandboxInputError as error:
        flash(str(error), "error")
    else:
        flash("Название пространства сохранено.", "success")
    return redirect(url_for("personal_sandbox.catalog"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/duplicate")
@login_required
def duplicate(workspace_id: int):
    owner_id = _require_workspace_owner()
    source = _owned_workspace(workspace_id)
    clone = duplicate_workspace(source, owner_id)
    return redirect(url_for("personal_sandbox.workspace", workspace_id=clone.id))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/archive")
@login_required
def archive(workspace_id: int):
    item = SandboxWorkspace.query.filter_by(id=int(workspace_id), owner_user_id=_require_workspace_owner()).filter(
        SandboxWorkspace.deleted_at.is_(None),
    ).with_for_update().first_or_404()
    participant_ids = _close_workspace_sessions(item, "archived")
    item.archived_at = moscow_now()
    item.updated_at = moscow_now()
    db.session.commit()
    _emit_sandbox_user_event(participant_ids, "workspace_session_closed", {"workspace_id": item.id, "reason": "archived"})
    flash("Пространство перемещено в архив.", "success")
    return redirect(url_for("personal_sandbox.catalog"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/restore")
@login_required
def restore(workspace_id: int):
    item = _owned_workspace(workspace_id, include_deleted=True)
    item.archived_at = None
    item.deleted_at = None
    item.updated_at = moscow_now()
    db.session.commit()
    flash("Пространство восстановлено.", "success")
    return redirect(url_for("personal_sandbox.catalog", view="active"))


@sandbox_bp.post("/sandbox/workspaces/<int:workspace_id>/delete")
@login_required
def delete(workspace_id: int):
    item = SandboxWorkspace.query.filter_by(id=int(workspace_id), owner_user_id=_require_workspace_owner()).filter(
        SandboxWorkspace.deleted_at.is_(None),
    ).with_for_update().first_or_404()
    if request.form.get("confirm") != "delete":
        abort(400, description="Подтвердите перенос в корзину.")
    participant_ids = _close_workspace_sessions(item, "deleted")
    item.deleted_at = moscow_now()
    item.updated_at = moscow_now()
    db.session.commit()
    _emit_sandbox_user_event(participant_ids, "workspace_session_closed", {"workspace_id": item.id, "reason": "deleted"})
    flash("Пространство перемещено в корзину. Его можно восстановить.", "success")
    return redirect(url_for("personal_sandbox.catalog"))


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/whiteboard")
@login_required
def whiteboard_get(workspace_id: int):
    item, capability = _accessible_workspace(workspace_id)
    if capability in {"viewer", "editor"}:
        audit_workspace_view(item, current_user.id)
    return jsonify({
        "workspace_id": item.id,
        "version": int(item.document_version or 0),
        "document": item.document_state,
        "permissions": {"role": capability, "can_edit": capability in {"owner", "editor"}, "can_present": False},
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    })


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/whiteboard/operations")
@login_required
def whiteboard_operations(workspace_id: int):
    item, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(item, capability)
    owner_id = int(item.owner_user_id)
    payload = request.get_json(silent=True) or {}
    try:
        result, accepted = persist_document_operations(
            workspace_id,
            owner_id,
            base_version=payload.get("base_version"),
            operations=payload.get("operations"),
            client_id=payload.get("client_id"),
            actor_user_id=current_user.id,
        )
    except LookupError:
        return _api_error("Пространство не найдено.", 404)
    except SandboxDocumentConflict as error:
        return jsonify({
            "success": False,
            "conflict": True,
            "error": str(error),
            "version": error.version,
            "document": error.document,
        }), 409
    except (SandboxInputError, ValueError) as error:
        return _api_error(str(error), 400)
    except Exception as error:
        from app.lessons.whiteboard_service import WhiteboardOperationError
        if isinstance(error, WhiteboardOperationError):
            return _api_error(str(error), 400)
        current_app.logger.exception("Sandbox whiteboard operation failed")
        return _api_error("Не удалось сохранить холст.", 500)
    _audit_editor_change(item, capability, "workspace_canvas_changed", {
        "operation_types": [
            str(operation.get("type") or "")[:64]
            for operation in payload.get("operations", [])
            if isinstance(operation, dict)
        ][:100],
    })
    if accepted and current_app.socketio:
        rows = SandboxWorkspaceOperation.query.filter(
            SandboxWorkspaceOperation.workspace_id == item.id,
            SandboxWorkspaceOperation.operation_id.in_(accepted),
        ).order_by(SandboxWorkspaceOperation.version.asc()).all()
        event_payload = {
            "workspace_id": item.id,
            "version": result["version"],
            "client_id": str(payload.get("client_id") or ""),
            "operations": [{**(row.payload or {}), "operation_id": row.operation_id, "version": row.version} for row in rows],
        }
        _emit_sandbox_user_event(authorized_workspace_user_ids(item), "workspace_operations", event_payload)
    return jsonify({"success": True, "accepted": accepted, **result})


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/preview-snapshot")
@login_required
@limiter.limit("20 per minute")
def refresh_workspace_preview(workspace_id: int):
    item, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(item, capability)
    current_version = int(item.document_version or 0)
    if item.preview_document_version >= current_version and item.preview_generated_at is not None:
        return jsonify({"success": True, "updated": False, "reason": "unchanged"})

    now = moscow_now()
    if item.preview_generated_at:
        last_generated_at = item.preview_generated_at
        if last_generated_at.tzinfo is None and now.tzinfo is not None:
            last_generated_at = last_generated_at.replace(tzinfo=now.tzinfo)
        elapsed = now - last_generated_at
        if elapsed < _PREVIEW_MIN_INTERVAL:
            retry_after = max(1, int((_PREVIEW_MIN_INTERVAL - elapsed).total_seconds()) + 1)
            return jsonify({"success": True, "updated": False, "reason": "throttled", "retry_after_seconds": retry_after})

    document = normalize_document(item.document_state)
    pages = document.get("pages") or []
    active_page_id = str(document.get("active_page_id") or "")
    active_page = next((page for page in pages if str(page.get("id")) == active_page_id), None)
    preview_page = active_page if active_page and active_page.get("objects") else next(
        (page for page in pages if page.get("objects")),
        active_page or (pages[0] if pages else None),
    )

    preview_svg = None
    if preview_page and preview_page.get("objects"):
        from app.lessons.routes import _whiteboard_svg

        preview_svg = _whiteboard_svg({"pages": [preview_page]})
        if len(preview_svg.encode("utf-8")) > _PREVIEW_MAX_BYTES:
            item.preview_svg = None
            item.preview_available = False
            item.preview_generated_at = now
            item.preview_document_version = current_version
            db.session.commit()
            return jsonify({"success": True, "updated": False, "reason": "snapshot_too_large"})

    item.preview_svg = preview_svg
    item.preview_available = bool(preview_svg)
    item.preview_document_version = current_version
    item.preview_generated_at = now
    db.session.commit()
    return jsonify({"success": True, "updated": True, "document_version": current_version})


def _build_canvas_preview_svg(canvas_data: dict | None) -> str | None:
    """Build a compact 480x270 SVG preview from the first page of BooCanvasOverlay state."""
    import html as _html

    if not isinstance(canvas_data, dict):
        return None
    pages = canvas_data.get("pages")
    first_strokes = []
    if isinstance(pages, list) and pages:
        p0 = pages[0] if isinstance(pages[0], dict) else {}
        first_strokes = p0.get("strokes") or []
    elif isinstance(canvas_data.get("strokes"), list):
        first_strokes = canvas_data.get("strokes") or []

    if not isinstance(first_strokes, list) or not first_strokes:
        return None

    min_x = float("inf")
    min_y = float("inf")
    max_x = float("-inf")
    max_y = float("-inf")
    drawable = []

    for s in first_strokes[:250]:
        if not isinstance(s, dict):
            continue
        pts = s.get("points")
        if isinstance(pts, list) and pts:
            coords = []
            for p in pts:
                if isinstance(p, dict) and p.get("x") is not None and p.get("y") is not None:
                    px, py = float(p["x"]), float(p["y"])
                    coords.append((px, py))
                    min_x, min_y = min(min_x, px), min(min_y, py)
                    max_x, max_y = max(max_x, px), max(max_y, py)
            if coords:
                drawable.append(("path", s, coords))
        elif all(k in s and s[k] is not None for k in ("x1", "y1", "x2", "y2")):
            x1, y1, x2, y2 = float(s["x1"]), float(s["y1"]), float(s["x2"]), float(s["y2"])
            min_x, min_y = min(min_x, x1, x2), min(min_y, y1, y2)
            max_x, max_y = max(max_x, x1, x2), max(max_y, y1, y2)
            drawable.append(("shape", s, (x1, y1, x2, y2)))

    if not drawable or min_x == float("inf"):
        return None

    pad = 24.0
    bw = max(max_x - min_x + pad * 2, 120.0)
    bh = max(max_y - min_y + pad * 2, 80.0)
    vw, vh = 480.0, 270.0
    scale = min(vw / bw, vh / bh)
    ox = (vw - bw * scale) / 2.0 - (min_x - pad) * scale
    oy = (vh - bh * scale) / 2.0 - (min_y - pad) * scale

    parts = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 270" width="480" height="270">',
        '<rect width="480" height="270" fill="#ffffff"/>',
    ]
    for kind, s, geom in drawable:
        color = _html.escape(str(s.get("color") or "#1e293b"), quote=True)
        if not color.startswith("#") and not color.startswith("rgb"):
            color = "#1e293b"
        width = max(1.2, min(8.0, float(s.get("width") or 3) * scale * 1.15))
        opacity = float(s.get("opacity") if s.get("opacity") is not None else 1.0)
        if kind == "path":
            d = " ".join(
                f"{'M' if i == 0 else 'L'}{x * scale + ox:.1f},{y * scale + oy:.1f}"
                for i, (x, y) in enumerate(geom[:120])
            )
            parts.append(
                f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width:.1f}" '
                f'stroke-linecap="round" stroke-linejoin="round" opacity="{opacity:.2f}"/>'
            )
        else:
            x1, y1, x2, y2 = geom
            sx1, sy1 = x1 * scale + ox, y1 * scale + oy
            sx2, sy2 = x2 * scale + ox, y2 * scale + oy
            t = str(s.get("tool") or s.get("type") or "")
            if t in ("ellipse", "circle"):
                cx, cy = (sx1 + sx2) / 2, (sy1 + sy2) / 2
                rx, ry = abs(sx2 - sx1) / 2, abs(sy2 - sy1) / 2
                parts.append(
                    f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" '
                    f'fill="none" stroke="{color}" stroke-width="{width:.1f}" opacity="{opacity:.2f}"/>'
                )
            elif t in ("rect", "rectangle", "box"):
                rx, ry = min(sx1, sx2), min(sy1, sy2)
                rw, rh = abs(sx2 - sx1), abs(sy2 - sy1)
                parts.append(
                    f'<rect x="{rx:.1f}" y="{ry:.1f}" width="{rw:.1f}" height="{rh:.1f}" rx="4" '
                    f'fill="none" stroke="{color}" stroke-width="{width:.1f}" opacity="{opacity:.2f}"/>'
                )
            else:
                parts.append(
                    f'<line x1="{sx1:.1f}" y1="{sy1:.1f}" x2="{sx2:.1f}" y2="{sy2:.1f}" '
                    f'stroke="{color}" stroke-width="{width:.1f}" stroke-linecap="round" opacity="{opacity:.2f}"/>'
                )
    parts.append("</svg>")
    svg = "".join(parts)
    if len(svg.encode("utf-8")) > 40 * 1024:
        return None
    return svg


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/canvas")
@login_required
def workspace_canvas_get(workspace_id: int):
    item = _owned_workspace(workspace_id)
    doc = item.document_state if isinstance(item.document_state, dict) else {}
    canvas = doc.get("canvas_overlay")
    if not isinstance(canvas, dict):
        canvas = {
            "version": 2,
            "pages": [{"id": "page_1", "title": "Страница 1", "background": "dots", "strokes": []}],
            "currentPageId": "page_1",
            "strokes": [],
        }
    return jsonify({
        "success": True,
        "strokes": canvas,
        "document_version": int(item.document_version or 0),
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    })


_PREVIEW_DATA_URL_RE = re.compile(
    r"^data:(image/(?:webp|jpeg|png));base64,([A-Za-z0-9+/=\s]+)$",
    re.IGNORECASE,
)
_PREVIEW_RASTER_MAX_BYTES = 75 * 1024


def _validate_preview_data_url(raw_value: object) -> str | None:
    if not isinstance(raw_value, str):
        return None
    val = raw_value.strip()
    m = _PREVIEW_DATA_URL_RE.fullmatch(val)
    if not m:
        return None
    mime = m.group(1).lower()
    b64 = re.sub(r"\s+", "", m.group(2))
    try:
        decoded = base64.b64decode(b64, validate=True)
    except (ValueError, binascii.Error):
        return None
    if not decoded or len(decoded) > _PREVIEW_RASTER_MAX_BYTES:
        return None
    return f"data:{mime};base64,{b64}"


def _serve_workspace_preview(item: SandboxWorkspace):
    stored = item.preview_svg
    if not stored:
        abort(404)
    if isinstance(stored, str) and stored.startswith("data:image/"):
        m = _PREVIEW_DATA_URL_RE.fullmatch(stored.strip())
        if not m:
            abort(404)
        mime = m.group(1).lower()
        raw_bytes = base64.b64decode(re.sub(r"\s+", "", m.group(2)))
        response = make_response(raw_bytes)
        response.mimetype = mime
        response.headers["Cache-Control"] = "private, max-age=300, immutable"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
    response = make_response(stored)
    response.mimetype = "image/svg+xml"
    response.headers["Cache-Control"] = "private, max-age=300, immutable"
    response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/canvas")
@login_required
def workspace_canvas_save(workspace_id: int):
    from sqlalchemy.orm.attributes import flag_modified

    item = _owned_workspace(workspace_id)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _api_error("Некорректный формат данных холста.", 400)
    strokes_data = payload.get("strokes")
    if not isinstance(strokes_data, dict):
        return _api_error("Отсутствуют данные холста.", 400)

    doc = dict(item.document_state) if isinstance(item.document_state, dict) else {}
    doc["canvas_overlay"] = strokes_data
    item.document_state = doc
    item.document_version = int(item.document_version or 0) + 1
    item.updated_at = moscow_now()
    flag_modified(item, "document_state")

    preview_updated = False
    if "preview_data_url" in payload:
        validated_raster = _validate_preview_data_url(payload.get("preview_data_url"))
        if validated_raster:
            item.preview_svg = validated_raster
            item.preview_available = True
            item.preview_document_version = item.document_version
            item.preview_generated_at = item.updated_at
            preview_updated = True
        elif payload.get("preview_empty") is True:
            item.preview_svg = None
            item.preview_available = False
            item.preview_document_version = item.document_version
            item.preview_generated_at = None
            preview_updated = True
    if not preview_updated and "preview_data_url" not in payload:
        preview_svg = _build_canvas_preview_svg(strokes_data)
        if preview_svg:
            item.preview_svg = preview_svg
            item.preview_available = True
            item.preview_document_version = item.document_version
            item.preview_generated_at = item.updated_at
        else:
            item.preview_svg = None
            item.preview_available = False
            item.preview_document_version = item.document_version
            item.preview_generated_at = None

    db.session.commit()
    return jsonify({
        "success": True,
        "document_version": int(item.document_version),
        "preview_available": bool(item.preview_available),
        "preview_document_version": int(item.preview_document_version or 0),
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    })


@sandbox_bp.get("/sandbox/workspaces/<int:workspace_id>/preview")
@login_required
def workspace_preview_image(workspace_id: int):
    item = SandboxWorkspace.query.filter_by(
        id=int(workspace_id),
        owner_user_id=_require_workspace_owner(),
        deleted_at=None,
    ).first_or_404()
    return _serve_workspace_preview(item)


@sandbox_bp.get("/sandbox/workspaces/<int:workspace_id>/preview.svg")
@login_required
def workspace_preview(workspace_id: int):
    item = SandboxWorkspace.query.filter_by(
        id=int(workspace_id),
        owner_user_id=_require_workspace_owner(),
        deleted_at=None,
    ).first_or_404()
    return _serve_workspace_preview(item)


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/assets")
@login_required
def workspace_assets_list(workspace_id: int):
    workspace, capability = _accessible_workspace(workspace_id)
    assets = (
        SandboxWorkspaceAsset.query.filter_by(workspace_id=workspace.id)
        .order_by(SandboxWorkspaceAsset.created_at.desc())
        .all()
    )
    return jsonify({
        "success": True,
        "assets": [
            {
                "asset_id": a.id,
                "name": a.original_name,
                "url": f"/sandbox/workspaces/{workspace.id}/assets/{a.id}",
                "mime_type": a.mime_type,
                "size": a.byte_size,
                "created_at": a.created_at.isoformat() if a.created_at else None,
            }
            for a in assets
        ],
    })


@sandbox_bp.delete("/sandbox/api/workspaces/<int:workspace_id>/assets/<asset_id>")
@login_required
def workspace_asset_delete(workspace_id: int, asset_id: str):
    workspace, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(workspace, capability)
    asset = SandboxWorkspaceAsset.query.filter_by(id=str(asset_id), workspace_id=workspace.id).first_or_404()
    storage_key = asset.storage_key
    db.session.delete(asset)
    db.session.commit()
    if storage_key:
        try:
            storage.delete_file(storage_key)
        except Exception:
            current_app.logger.exception("Failed to remove deleted Sandbox asset file")
    return jsonify({"success": True, "asset_id": str(asset_id)})


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/reference-canvas")
@login_required
def workspace_reference_canvas_get(workspace_id: int):
    workspace, capability = _accessible_workspace(workspace_id)
    doc = workspace.document_state if isinstance(workspace.document_state, dict) else {}
    ref = doc.get("reference_canvas")
    if not isinstance(ref, dict):
        ref = {"images": [], "strokes": [], "panX": 0, "panY": 0, "scale": 1.0}
    return jsonify({"success": True, "reference_canvas": ref})


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/reference-canvas")
@login_required
def workspace_reference_canvas_save(workspace_id: int):
    from sqlalchemy.orm.attributes import flag_modified

    workspace, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(workspace, capability)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _api_error("Некорректный формат данных шпаргалки.", 400)
    raw_images = payload.get("images")
    if not isinstance(raw_images, list):
        raw_images = []
    # Never persist multi-megabyte data:image URIs inside document_state JSON.
    safe_images = []
    for img in raw_images[:80]:
        if not isinstance(img, dict):
            continue
        src = str(img.get("src") or "").strip()
        if not src or src.startswith("data:image/") and len(src) > 64 * 1024:
            continue
        safe_images.append({
            "id": str(img.get("id") or "")[:80],
            "asset_id": str(img.get("asset_id") or "")[:80] or None,
            "src": src[:2048],
            "x": float(img.get("x") or 0),
            "y": float(img.get("y") or 0),
            "width": float(img.get("width") or 260),
            "height": float(img["height"]) if img.get("height") is not None else None,
        })
    strokes = payload.get("strokes") if isinstance(payload.get("strokes"), list) else []
    encoded_size = len(json.dumps({"images": safe_images, "strokes": strokes}, ensure_ascii=False).encode("utf-8"))
    if encoded_size > 512 * 1024:
        return _api_error("Состояние шпаргалки слишком велико.", 413)
    ref_state = {
        "images": safe_images,
        "strokes": strokes[:1000],
        "panX": float(payload.get("panX") or 0),
        "panY": float(payload.get("panY") or 0),
        "scale": float(payload.get("scale") or 1.0),
    }
    doc = dict(workspace.document_state) if isinstance(workspace.document_state, dict) else {}
    doc["reference_canvas"] = ref_state
    workspace.document_state = doc
    workspace.updated_at = moscow_now()
    flag_modified(workspace, "document_state")
    db.session.commit()
    return jsonify({"success": True, "reference_canvas": ref_state})


@sandbox_bp.get("/sandbox/api/theory-library")
@login_required
def sandbox_theory_library():
    from app.lessons.routes import _theory_os_sections
    from app.models import Course, TheoryBlock

    block_id_raw = request.args.get("block_id")
    if block_id_raw:
        try:
            block_id = int(block_id_raw)
        except (TypeError, ValueError):
            return _api_error("Материал не найден.", 404)
        block = TheoryBlock.query.get(block_id)
        if not block or not (block.content or "").strip() or (block.content or "").lstrip().startswith("<!--status:draft-->"):
            return _api_error("Материал не найден.", 404)
        return jsonify({
            "success": True,
            "id": block.id,
            "title": block.title,
            "course_id": block.course_id,
            "task_number": block.task_number,
            "sections": _theory_os_sections(block),
        })

    q = " ".join((request.args.get("q") or "").split()).lower()
    course_filter = request.args.get("course_id", type=int)

    courses_q = Course.query.order_by(Course.title.asc()).all()
    courses = [{"id": c.id, "title": c.title} for c in courses_q]

    blocks_q = TheoryBlock.query
    if course_filter:
        blocks_q = blocks_q.filter_by(course_id=course_filter)
    blocks = blocks_q.order_by(TheoryBlock.course_id.asc(), TheoryBlock.position.asc(), TheoryBlock.id.asc()).all()

    items = []
    for block in blocks:
        content = (block.content or "").strip()
        if not content or content.lstrip().startswith("<!--status:draft-->"):
            continue
        title = str(block.title or "Материал")
        if q and q not in title.lower():
            continue
        items.append({
            "id": block.id,
            "title": title,
            "course_id": block.course_id,
            "task_number": block.task_number,
        })
        if len(items) >= 200:
            break

    return jsonify({"success": True, "courses": courses, "items": items})


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/whiteboard/assets")
@login_required
@limiter.limit("30 per minute")
def whiteboard_asset_upload(workspace_id: int):
    workspace, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(workspace, capability)
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        return _api_error("Выберите файл для загрузки.", 400)
    raw = uploaded.read(_ASSET_MAX_BYTES + 1)
    storage_key = None
    try:
        mime_type = _asset_mime(uploaded.filename, uploaded.mimetype, raw)
        if mime_type == "image/svg+xml":
            raw = _safe_svg(raw)
        asset, storage_key = _store_workspace_asset(workspace, raw, uploaded.filename, mime_type)
        db.session.commit()
    except WhiteboardOperationError as error:
        db.session.rollback()
        if storage_key:
            try:
                storage.delete_file(storage_key)
            except Exception:
                current_app.logger.exception("Failed to clean up rejected Sandbox asset")
        return _api_error(str(error), 413 if len(raw) > _ASSET_MAX_BYTES else 400)
    except Exception:
        db.session.rollback()
        if storage_key:
            try:
                storage.delete_file(storage_key)
            except Exception:
                current_app.logger.exception("Failed to clean up incomplete Sandbox asset upload")
        current_app.logger.exception("Sandbox asset upload failed")
        return _api_error("Не удалось сохранить материал.", 500)
    _audit_editor_change(workspace, capability, "workspace_asset_uploaded", {
        "asset_id": asset.id, "mime_type": asset.mime_type, "byte_size": asset.byte_size,
    })
    return jsonify({"success": True, "asset": {
        "asset_id": asset.id,
        "name": asset.original_name,
        "url": f"/sandbox/workspaces/{workspace.id}/assets/{asset.id}",
        "mime_type": asset.mime_type,
        "size": asset.byte_size,
    }}), 201


@sandbox_bp.get("/sandbox/workspaces/<int:workspace_id>/assets/<asset_id>")
@login_required
def whiteboard_asset_get(workspace_id: int, asset_id: str):
    workspace, capability = _accessible_workspace(workspace_id)
    asset = SandboxWorkspaceAsset.query.filter_by(id=str(asset_id), workspace_id=workspace.id).first_or_404()
    if capability in {"viewer", "editor"}:
        audit_workspace_view(workspace, current_user.id)
    try:
        raw = _read_workspace_asset(asset)
    except FileNotFoundError:
        abort(404)
    except Exception:
        current_app.logger.exception("Sandbox asset could not be read")
        abort(503)
    response = send_file(
        BytesIO(raw),
        mimetype=asset.mime_type,
        as_attachment=False,
        download_name=asset.original_name,
        max_age=0,
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; sandbox"
    return response


def _materialize_sandbox_import_assets(workspace: SandboxWorkspace, pages: list[dict], storage_keys: list[str]) -> list[str]:
    warnings: list[str] = []
    total = 0
    for page in pages:
        for item in page.get("objects") or []:
            if item.get("type") not in {"image", "file"}:
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            data_url = data.get("data_url")
            if not isinstance(data_url, str):
                data_url = ""
            match = re.fullmatch(r"data:([^;,]+);base64,([A-Za-z0-9+/=\r\n]+)", data_url, re.IGNORECASE)
            if not match:
                item["type"] = "sticky"
                item["data"] = {"text": f"Вложение не включено в файл: {str(data.get('name') or 'материал')[:120]}"}
                warnings.append("Одно вложение заменено заметкой: исходный файл не был встроен в импорт")
                continue
            try:
                raw = base64.b64decode(match.group(2), validate=True)
            except (ValueError, binascii.Error):
                item["type"] = "sticky"
                item["data"] = {"text": "Вложение не удалось прочитать: некорректный файл"}
                warnings.append("Одно вложение пропущено: некорректные данные файла")
                continue
            total += len(raw)
            if total > _ASSET_MAX_BYTES:
                raise WhiteboardOperationError("Общий размер встроенных вложений превышает 20 МБ.")
            mime_type = _asset_mime(data.get("name") or "imported", match.group(1), raw)
            if mime_type == "image/svg+xml":
                raw = _safe_svg(raw)
            asset, key = _store_workspace_asset(
                workspace,
                raw,
                str(data.get("name") or "Вложение"),
                mime_type,
            )
            storage_keys.append(key)
            data.update({
                "asset_id": asset.id,
                "name": asset.original_name,
                "url": f"/sandbox/workspaces/{workspace.id}/assets/{asset.id}",
                "mime_type": mime_type,
                "size": asset.byte_size,
            })
            data.pop("data_url", None)
            if mime_type == "application/pdf":
                item["type"] = "file"
            else:
                item["type"] = "image"
            item["data"] = data
    return warnings


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/whiteboard/import")
@login_required
@limiter.limit("10 per minute")
def whiteboard_import(workspace_id: int):
    workspace, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(workspace, capability)
    uploaded = request.files.get("file")
    if not uploaded or not uploaded.filename:
        return _api_error("Выберите файл для импорта.", 400)
    raw = uploaded.read(_ASSET_MAX_BYTES + 1)
    if len(raw) > _ASSET_MAX_BYTES:
        return _api_error("Максимальный размер файла — 20 МБ.", 413)
    extension = os.path.splitext(uploaded.filename)[1].lower()
    warnings: list[str] = []
    converted_count = 0
    storage_keys: list[str] = []
    operation_id = uuid.uuid4().hex
    try:
        if extension in {".json", ".boostudy"} or uploaded.mimetype in {"application/json", "application/vnd.boostudy.board+json"}:
            payload = json.loads(raw.decode("utf-8-sig"))
            if isinstance(payload, dict) and payload.get("format") == "boostudy.board":
                pages, warnings, converted_count = import_boostudy_payload(payload)
            elif isinstance(payload, dict) and payload.get("type") == "excalidraw":
                pages, warnings, converted_count = import_excalidraw_payload(payload, uploaded.filename)
            else:
                raise WhiteboardOperationError("Формат файла BooStudy или Excalidraw не распознан.")
            warnings.extend(_materialize_sandbox_import_assets(workspace, pages, storage_keys))
        elif extension == ".pdf" or uploaded.mimetype == "application/pdf":
            if not raw.startswith(b"%PDF-"):
                raise WhiteboardOperationError("PDF-файл повреждён или имеет неверный формат.")
            asset, key = _store_workspace_asset(workspace, raw, uploaded.filename, "application/pdf")
            storage_keys.append(key)
            pages, warnings, converted_count = normalize_import_pages([{
                "id": "pdf-page",
                "title": os.path.splitext(uploaded.filename)[0],
                "objects": [{"id": "pdf-material", "type": "file", "x": 120, "y": 120, "width": 720, "height": 480, "locked": True, "data": {}}],
            }])
            pages[0]["objects"][0]["data"].update({
                "asset_id": asset.id, "name": asset.original_name,
                "url": f"/sandbox/workspaces/{workspace.id}/assets/{asset.id}",
                "mime_type": asset.mime_type, "size": asset.byte_size,
            })
        elif extension == ".svg" or uploaded.mimetype == "image/svg+xml":
            safe_raw = _safe_svg(raw)
            asset, key = _store_workspace_asset(workspace, safe_raw, uploaded.filename, "image/svg+xml")
            storage_keys.append(key)
            pages, warnings, converted_count = normalize_import_pages([{
                "id": "svg-page",
                "title": os.path.splitext(uploaded.filename)[0],
                "objects": [{"id": "svg-material", "type": "image", "x": 120, "y": 120, "width": 720, "height": 480, "locked": True, "data": {}}],
            }])
            pages[0]["objects"][0]["data"].update({
                "asset_id": asset.id, "name": asset.original_name,
                "url": f"/sandbox/workspaces/{workspace.id}/assets/{asset.id}",
                "mime_type": asset.mime_type, "size": asset.byte_size,
            })
        else:
            raise WhiteboardOperationError("Поддерживаются .boostudy.json, .excalidraw, .pdf и .svg.")

        db.session.flush()
        base_version = request.form.get("base_version", request.headers.get("X-Base-Version", workspace.document_version))
        result, accepted = persist_document_operations(
            workspace.id,
            workspace.owner_user_id,
            base_version=base_version,
            operations=[{
                "operation_id": operation_id,
                "type": "page.import",
                "pages": pages,
                "warnings": warnings,
                "converted_count": converted_count,
            }],
            client_id=request.headers.get("X-Client-ID") or f"sandbox-import-{current_user.id}",
            actor_user_id=current_user.id,
        )
    except (UnicodeDecodeError, json.JSONDecodeError):
        db.session.rollback()
        for key in storage_keys:
            try:
                storage.delete_file(key)
            except Exception:
                current_app.logger.exception("Failed to clean up invalid Sandbox import asset")
        return _api_error("Файл содержит некорректный JSON.", 400)
    except SandboxDocumentConflict as error:
        db.session.rollback()
        for key in storage_keys:
            try:
                storage.delete_file(key)
            except Exception:
                current_app.logger.exception("Failed to clean up conflicting Sandbox import asset")
        return jsonify({"success": False, "conflict": True, "error": str(error), "version": error.version, "document": error.document}), 409
    except (WhiteboardOperationError, SandboxInputError, ValueError) as error:
        db.session.rollback()
        for key in storage_keys:
            try:
                storage.delete_file(key)
            except Exception:
                current_app.logger.exception("Failed to clean up rejected Sandbox import asset")
        return _api_error(str(error), 400)
    except Exception:
        db.session.rollback()
        for key in storage_keys:
            try:
                storage.delete_file(key)
            except Exception:
                current_app.logger.exception("Failed to clean up failed Sandbox import asset")
        current_app.logger.exception("Sandbox whiteboard import failed")
        return _api_error("Не удалось импортировать страницы.", 500)

    _audit_editor_change(workspace, capability, "workspace_pages_imported", {"page_count": len(pages)})
    if accepted and current_app.socketio:
        rows = SandboxWorkspaceOperation.query.filter_by(workspace_id=workspace.id, operation_id=operation_id).all()
        event_operations = [{**(row.payload or {}), "operation_id": row.operation_id, "version": row.version} for row in rows]
        _emit_sandbox_user_event(authorized_workspace_user_ids(workspace), "workspace_operations", {
            "workspace_id": workspace.id,
            "version": result["version"],
            "client_id": request.headers.get("X-Client-ID"),
            "operations": event_operations,
        })
    return jsonify({
        "success": True,
        "imported_page_ids": [page["id"] for page in pages],
        "warnings": warnings,
        "converted_count": converted_count,
        "document": result["document"],
        "version": result["version"],
        "accepted": accepted,
    })


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/whiteboard/export")
@login_required
def whiteboard_export(workspace_id: int):
    workspace, capability = _accessible_workspace(workspace_id)
    if capability in {"viewer", "editor"}:
        audit_workspace_view(workspace, current_user.id)
    export_format = (request.args.get("format") or "boostudy").lower()
    scope = (request.args.get("scope") or "all").lower()
    if export_format not in {"boostudy", "excalidraw", "svg", "pdf"} or scope not in {"all", "page", "frame"}:
        return _api_error("Неподдерживаемый формат или область экспорта.", 400)
    document = boostudy_export(workspace.document_state)["document"]
    if scope != "all":
        page_id = request.args.get("page_id") or document.get("active_page_id")
        page = next((row for row in document.get("pages") or [] if row.get("id") == page_id), None)
        if not page:
            return _api_error("Страница для экспорта не найдена.", 404)
        if scope == "page":
            document["pages"] = [page]
            document["active_page_id"] = page["id"]
        else:
            frame_id = request.args.get("frame_id")
            frame = next((row for row in page.get("objects") or [] if row.get("id") == frame_id and row.get("type") == "frame"), None)
            if not frame:
                return _api_error("Фрейм для экспорта не найден.", 404)
            selected_ids = {frame["id"]}
            selected_ids.update(row["id"] for row in page.get("objects") or [] if (row.get("data") or {}).get("frame_id") == frame["id"])
            document["pages"] = [{**page, "objects": [row for row in page.get("objects") or [] if row.get("id") in selected_ids]}]
            document["active_page_id"] = page["id"]
    pages = document.get("pages") or []
    asset_ids = {
        str((row.get("data") or {}).get("asset_id"))
        for page in pages for row in (page.get("objects") or [])
        if row.get("type") in {"image", "file"} and (row.get("data") or {}).get("asset_id")
    }
    assets = {row.id: row for row in SandboxWorkspaceAsset.query.filter(
        SandboxWorkspaceAsset.workspace_id == workspace.id,
        SandboxWorkspaceAsset.id.in_(asset_ids),
    ).all()} if asset_ids else {}
    if set(assets) != asset_ids:
        return _api_error("Не удалось найти один из материалов для экспорта.", 409)
    stem = re.sub(r"[^\w\-а-яА-ЯёЁ]+", "-", str(pages[0].get("title") if pages else workspace.name), flags=re.UNICODE).strip("-") or "boostudy-board"
    try:
        if export_format in {"boostudy", "excalidraw"}:
            total_embedded = 0
            if export_format == "boostudy":
                payload = {"format": "boostudy.board", "format_version": 1, "document": document}
                for page in pages:
                    for item in page.get("objects") or []:
                        data = item.get("data") if isinstance(item.get("data"), dict) else {}
                        asset = assets.get(str(data.get("asset_id") or ""))
                        if not asset:
                            continue
                        raw_asset = _read_workspace_asset(asset)
                        total_embedded += len(raw_asset)
                        data["data_url"] = f"data:{asset.mime_type};base64,{base64.b64encode(raw_asset).decode('ascii')}"
            else:
                payload = excalidraw_export(document)
                for element in payload.get("elements") or []:
                    if element.get("type") != "image":
                        continue
                    custom = element.get("customData") if isinstance(element.get("customData"), dict) else {}
                    source_object = next((obj for page in pages for obj in (page.get("objects") or []) if obj.get("id") == element.get("id")), None)
                    data = source_object.get("data") if isinstance(source_object, dict) and isinstance(source_object.get("data"), dict) else {}
                    asset = assets.get(str(data.get("asset_id") or ""))
                    if not asset:
                        continue
                    raw_asset = _read_workspace_asset(asset)
                    total_embedded += len(raw_asset)
                    file_id = str(data.get("file_id") or element.get("id"))
                    payload["files"][file_id] = {
                        "mimeType": asset.mime_type,
                        "id": file_id,
                        "dataURL": f"data:{asset.mime_type};base64,{base64.b64encode(raw_asset).decode('ascii')}",
                        "created": int(moscow_now().timestamp() * 1000),
                    }
            if total_embedded > _ASSET_MAX_BYTES:
                return _api_error("Вложения превышают общий лимит экспорта 20 МБ.", 413)
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
            return send_file(BytesIO(raw), mimetype="application/json", as_attachment=True, download_name=f"{stem}.{'boostudy.json' if export_format == 'boostudy' else 'excalidraw'}")
        from app.lessons.routes import _whiteboard_pdf, _whiteboard_svg
        if export_format == "svg":
            raw = _whiteboard_svg(document).encode("utf-8")
            return send_file(BytesIO(raw), mimetype="image/svg+xml", as_attachment=True, download_name=f"{stem}.svg")
        raw = _whiteboard_pdf(0, document)
        return send_file(BytesIO(raw), mimetype="application/pdf", as_attachment=True, download_name=f"{stem}.pdf")
    except (WhiteboardOperationError, RuntimeError) as error:
        return _api_error(str(error), 503 if isinstance(error, RuntimeError) else 400)
    except Exception:
        current_app.logger.exception("Sandbox whiteboard export failed")
        return _api_error("Не удалось подготовить экспорт.", 500)


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/pages/<page_id>/state")
@login_required
def page_state_get(workspace_id: int, page_id: str):
    item, capability = _accessible_workspace(workspace_id)
    if capability in {"viewer", "editor"}:
        audit_workspace_view(item, current_user.id)
    try:
        result = load_page_state(workspace_id, item.owner_user_id, page_id)
    except LookupError:
        return _api_error("Страница не найдена.", 404)
    return jsonify(result)


@sandbox_bp.put("/sandbox/api/workspaces/<int:workspace_id>/pages/<page_id>/state")
@login_required
def page_state_put(workspace_id: int, page_id: str):
    item, capability = _accessible_workspace(workspace_id)
    _require_workspace_editor(item, capability)
    owner_id = int(item.owner_user_id)
    payload = request.get_json(silent=True) or {}
    try:
        result = save_page_state(
            workspace_id,
            owner_id,
            int(current_user.id),
            page_id,
            payload.get("expected_version"),
            payload.get("state"),
        )
    except LookupError:
        return _api_error("Пространство или страница не найдены.", 404)
    except SandboxDocumentConflict as error:
        return jsonify({
            "success": False,
            "conflict": True,
            "error": str(error),
            "version": error.version,
            "state": error.document.get("state", {}),
        }), 409
    except SandboxInputError as error:
        return _api_error(str(error), 400)
    _audit_editor_change(item, capability, "workspace_page_state_changed", {"page_id": page_id})
    if current_app.socketio:
        _emit_sandbox_user_event(authorized_workspace_user_ids(item), "workspace_page_state_updated", {
            "workspace_id": item.id,
            "page_id": page_id,
            "version": result["version"],
            "actor_user_id": int(current_user.id),
        })
    return jsonify({"success": True, **result})


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/run-code")
@login_required
@limiter.limit("10 per minute")
def run_workspace_code(workspace_id: int):
    _require_workspace_owner()
    workspace = _owned_workspace(workspace_id)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _api_error("Некорректный запрос запуска.", 400)
    code = payload.get("code")
    page_id = str(payload.get("page_id") or "").strip()
    if not isinstance(code, str) or len(code.encode("utf-8")) > 64 * 1024:
        return _api_error("Код должен быть текстом размером до 64 КБ.", 400)
    if not page_id or not is_allowed_workspace_page_id(workspace.document_state, page_id):
        return _api_error("Страница не найдена.", 404)

    stdout, stderr, turtle_png = run_python_sandbox(
        normalize_leading_tabs_to_spaces(code),
        timeout_sec=15,
    )
    return jsonify({
        "success": not bool(stderr),
        "stdout": stdout[:48_000],
        "stderr": stderr[:48_000],
        "output_truncated": len(stdout) > 48_000 or len(stderr) > 48_000,
        "turtle_png": turtle_png,
        "page_id": page_id,
    })


_SAFE_RUN_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,126}$")
_ALLOWED_RUN_FILE_EXTS = (".txt", ".csv", ".py", ".json", ".dat")
_MAX_RUN_CODE_BYTES = 24_000
_MAX_RUN_STDIN_BYTES = 65_536
_MAX_RUN_FILES_COUNT = 16
_MAX_RUN_TOTAL_FILES_BYTES = 6 * 1024 * 1024
_MAX_RUN_OUTPUT_BYTES = 200 * 1024
_OUTPUT_TRUNCATION_NOTE = "\n... Вывод сокращён (превышен лимит 200 КБ)"


def _is_safe_run_filename(name: object, *, require_py: bool = False) -> bool:
    if not isinstance(name, str) or not name or len(name) > 127:
        return False
    if "/" in name or "\\" in name or ".." in name or "\x00" in name:
        return False
    if not _SAFE_RUN_FILENAME_RE.match(name):
        return False
    lower = name.lower()
    if require_py:
        return lower.endswith(".py")
    return lower.endswith(_ALLOWED_RUN_FILE_EXTS)


def _cap_output_bytes(text: str, limit: int = _MAX_RUN_OUTPUT_BYTES) -> tuple[str, bool]:
    raw = (text or "").encode("utf-8", errors="replace")
    if len(raw) <= limit:
        return text or "", False
    head = raw[:limit].decode("utf-8", errors="ignore")
    return head + _OUTPUT_TRUNCATION_NOTE, True


def _validate_run_python_payload(payload: object) -> tuple[str, str, list[tuple[str, bytes, bool]], str, float]:
    if not isinstance(payload, dict):
        raise ValueError("Некорректный запрос запуска.")
    code = payload.get("code")
    if not isinstance(code, str) or not code.strip() or "\x00" in code:
        raise ValueError("Код должен быть непустой строкой.")
    if len(code.encode("utf-8")) > _MAX_RUN_CODE_BYTES:
        raise ValueError("Код превышает допустимый размер (24 КБ).")
    entry_file = str(payload.get("entry_file") or "main.py").strip()
    if not _is_safe_run_filename(entry_file, require_py=True):
        raise ValueError("Недопустимое имя основного файла.")
    stdin_text = payload.get("stdin", "")
    if not isinstance(stdin_text, str):
        raise ValueError("Ввод (stdin) должен быть строкой.")
    if len(stdin_text.encode("utf-8")) > _MAX_RUN_STDIN_BYTES:
        raise ValueError("Ввод (stdin) превышает допустимый размер (64 КБ).")
    raw_timeout = payload.get("timeout_sec", 8)
    try:
        timeout_sec = max(1.0, min(float(raw_timeout), 10.0))
    except (TypeError, ValueError):
        timeout_sec = 8.0

    raw_files = payload.get("files") or {}
    if not isinstance(raw_files, dict):
        raise ValueError("Поле files должно быть словарём.")
    if len(raw_files) > _MAX_RUN_FILES_COUNT:
        raise ValueError(f"Максимум файлов в одном запуске: {_MAX_RUN_FILES_COUNT}.")

    task_files: list[tuple[str, bytes, bool]] = []
    total_bytes = 0
    for name, content in raw_files.items():
        if name == entry_file:
            continue
        if not _is_safe_run_filename(name):
            raise ValueError(f"Недопустимое имя файла: {name}")
        if not isinstance(content, str):
            raise ValueError(f"Содержимое файла {name} должно быть текстом.")
        encoded = content.encode("utf-8")
        total_bytes += len(encoded)
        if total_bytes > _MAX_RUN_TOTAL_FILES_BYTES:
            raise ValueError("Суммарный размер файлов превышает лимит 6 МБ.")
        task_files.append((name, encoded, True))
    return code, entry_file, task_files, stdin_text, timeout_sec


@sandbox_bp.post("/sandbox/api/run-python")
@login_required
@limiter.limit("30 per minute")
def run_python_server_api():
    """Isolated CPython 3.12 execution endpoint with VFS file forwarding and stdin."""
    payload = request.get_json(silent=True)
    try:
        code, entry_file, task_files, stdin_text, timeout_sec = _validate_run_python_payload(payload)
    except ValueError as exc:
        return jsonify({
            "ok": False,
            "stdout": "",
            "stderr": str(exc),
            "exit_code": 2,
            "duration_ms": 0,
            "timed_out": False,
            "engine": "server-python",
            "python_version": "3.12.16",
        }), 400

    # Release PostgreSQL connection BEFORE network call to isolated sandbox container.
    db.session.remove()

    started = time.perf_counter()
    from app.sandbox.turtle_prelude import extract_turtle_payload, prepare_turtle_code
    normalized = normalize_leading_tabs_to_spaces(code)
    exec_code, used_turtle_prelude = prepare_turtle_code(normalized)
    if used_turtle_prelude and len(exec_code.encode("utf-8")) > 24_000:
        exec_code, used_turtle_prelude = normalized, False
    try:
        result = run_python_code(
            exec_code,
            task_files=task_files,
            input_text=stdin_text,
        )
    except PythonSandboxUnavailable as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        return jsonify({
            "ok": False,
            "stdout": "",
            "stderr": str(exc) or "Серверный Python временно недоступен.",
            "exit_code": -1,
            "duration_ms": duration_ms,
            "timed_out": False,
            "engine": "server-python",
            "python_version": "3.12.16",
        }), 503

    duration_ms = int((time.perf_counter() - started) * 1000)
    extracted = extract_turtle_payload(result, used_prelude=used_turtle_prelude)
    raw_stdout = extracted["stdout"]
    raw_stderr = extracted["stderr"]
    stdout, out_trunc = _cap_output_bytes(raw_stdout)
    stderr, err_trunc = _cap_output_bytes(raw_stderr)

    timed_out = "Превышено время выполнения" in raw_stderr
    if timed_out:
        stderr = f"Превышено время выполнения ({int(round(timeout_sec))} с). Проверьте, нет ли бесконечного цикла"
        ok = False
        exit_code = 124
    else:
        ok = not bool(raw_stderr.strip())
        exit_code = 0 if ok else 1

    return jsonify({
        "ok": ok,
        "stdout": stdout,
        "stderr": stderr,
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "timed_out": timed_out,
        "output_truncated": out_trunc or err_trunc,
        "turtle_png": extracted["turtle_b64"],
        "turtle_mime": extracted["turtle_mime"],
        "turtle_data": extracted["turtle_data"],
        "entry_file": entry_file,
        "engine": "server-python",
        "python_version": "3.12.16",
    })


@sandbox_bp.get("/sandbox/api/skill-trainer")
@login_required
def skill_trainer_catalog():
    student_id = _require_student()
    return jsonify({"success": True, **list_skill_catalog(student_id)})


@sandbox_bp.get("/sandbox/api/skill-trainer/history")
@login_required
def skill_trainer_history():
    student_id = _require_student()
    raw_skill_id = request.args.get("skill_id")
    try:
        skill_id = int(raw_skill_id) if raw_skill_id else None
        limit = int(request.args.get("limit", 40))
    except (TypeError, ValueError):
        return _api_error("Некорректные параметры истории.", 400)
    if skill_id is not None and skill_id < 1:
        return _api_error("Некорректный навык.", 400)
    return jsonify({"success": True, "attempts": history_for_user(student_id, skill_id, limit)})


@sandbox_bp.post("/sandbox/api/skill-trainer/sessions")
@login_required
@limiter.limit("20 per minute")
def skill_trainer_start():
    student_id = _require_student()
    payload = request.get_json(silent=True) or {}
    try:
        skill_id = int(payload.get("skill_id"))
        session, created = start_or_resume_session(student_id, skill_id, payload.get("mode", "practice"))
    except (TypeError, ValueError):
        return _api_error("Выберите навык для тренировки.", 400)
    except LookupError as error:
        return _api_error(str(error), 404)
    except PracticeInputError as error:
        return _api_error(str(error), 409)
    from app.sandbox.practice_service import _session_payload
    return jsonify({"success": True, "created": created, "session": _session_payload(session)}), 201 if created else 200


@sandbox_bp.get("/sandbox/api/skill-trainer/sessions/<session_id>")
@login_required
def skill_trainer_get_session(session_id: str):
    student_id = _require_student()
    try:
        session = get_session(student_id, session_id)
    except LookupError as error:
        return _api_error(str(error), 404)
    from app.sandbox.practice_service import _session_payload
    return jsonify({"success": True, "session": _session_payload(session)})


@sandbox_bp.post("/sandbox/api/skill-trainer/sessions/<session_id>/next")
@login_required
@limiter.limit("30 per minute")
def skill_trainer_next(session_id: str):
    student_id = _require_student()
    try:
        session, advanced = advance_session(student_id, session_id)
    except LookupError as error:
        return _api_error(str(error), 404)
    except PracticeInputError as error:
        return _api_error(str(error), 409)
    from app.sandbox.practice_service import _session_payload
    return jsonify({"success": True, "advanced": advanced, "session": _session_payload(session)})


@sandbox_bp.post("/sandbox/api/skill-trainer/sessions/<session_id>/attempts")
@login_required
@limiter.limit("30 per minute")
def skill_trainer_submit(session_id: str):
    student_id = _require_student()
    payload = request.get_json(silent=True) or {}
    try:
        attempt, feedback, created = submit_answer(
            student_id,
            session_id,
            payload.get("answer"),
            payload.get("idempotency_key"),
            payload.get("hints_used", 0),
        )
    except LookupError as error:
        return _api_error(str(error), 404)
    except PracticeInputError as error:
        return _api_error(str(error), 409)
    from app.sandbox.practice_service import _attempt_payload
    return jsonify({
        "success": True,
        "created": created,
        "attempt": _attempt_payload(attempt),
        "feedback": feedback,
    }), 201 if created else 200


@sandbox_bp.post("/sandbox/api/admin/skill-bindings")
@login_required
@limiter.limit("30 per hour")
def create_skill_binding():
    _require_skill_curator()
    payload = request.get_json(silent=True) or {}
    try:
        binding = create_verified_binding(
            payload.get("skill_id"),
            payload.get("task_id"),
            current_user.id,
            payload.get("source_reference"),
            payload.get("feedback_text"),
        )
    except (TypeError, ValueError):
        return _api_error("Укажите корректные навык и задание.", 400)
    except PracticeInputError as error:
        return _api_error(str(error), 400)
    return jsonify({
        "success": True,
        "binding_id": binding.id,
        "skill_id": binding.skill_id,
        "task_id": binding.task_id,
        "verified_at": binding.verified_at.isoformat(),
    }), 201


@sandbox_bp.get("/sandbox/admin/skill-bindings")
@login_required
def admin_skill_bindings_page():
    _require_skill_curator()
    return render_template("sandbox/admin_skill_bindings.html")


@sandbox_bp.get("/sandbox/api/admin/skill-bindings/catalog")
@login_required
@limiter.limit("60 per minute")
def admin_skill_binding_catalog():
    _require_skill_curator()
    from core.db_models import ExamSkill, Tasks

    kind = str(request.args.get("kind") or "").strip().lower()
    query_text = " ".join(str(request.args.get("q") or "").split())[:120]
    if kind not in {"skills", "tasks", "bindings"}:
        return _api_error("Неизвестный тип каталога.", 400)

    if kind == "skills":
        if len(query_text) < 2:
            return jsonify({"success": True, "items": []})
        skill_query = ExamSkill.query.filter(ExamSkill.is_active.is_(True))
        if query_text.isdigit():
            numeric = int(query_text)
            skill_query = skill_query.filter(or_(
                ExamSkill.skill_id == numeric,
                ExamSkill.title.contains(query_text, autoescape=True),
                ExamSkill.topic.contains(query_text, autoescape=True),
            ))
        else:
            skill_query = skill_query.filter(or_(
                ExamSkill.title.contains(query_text, autoescape=True),
                ExamSkill.subject.contains(query_text, autoescape=True),
                ExamSkill.topic.contains(query_text, autoescape=True),
                ExamSkill.subtopic.contains(query_text, autoescape=True),
            ))
        rows = skill_query.order_by(ExamSkill.subject.asc(), ExamSkill.title.asc()).limit(20).all()
        return jsonify({"success": True, "items": [{
            "id": int(row.skill_id),
            "title": row.title,
            "subject": row.subject or "",
            "topic": row.topic or "",
            "task_number": row.task_number,
        } for row in rows]})

    if kind == "tasks":
        if len(query_text) < 2:
            return jsonify({"success": True, "items": []})
        task_query = Tasks.query.filter(Tasks.is_active.is_(True))
        if query_text.isdigit():
            numeric = int(query_text)
            task_query = task_query.filter(or_(Tasks.task_id == numeric, Tasks.task_number == numeric))
        else:
            task_query = task_query.filter(or_(
                Tasks.source_name.contains(query_text, autoescape=True),
                Tasks.source_key.contains(query_text, autoescape=True),
                Tasks.content_html.contains(query_text, autoescape=True),
            ))
        candidates = task_query.order_by(Tasks.task_id.desc()).limit(50).all()
        items = []
        for task in candidates:
            if not checker_is_available(task):
                continue
            safe = present_task(task, None)
            content_text = re.sub(r"(?is)<img\b[^>]*>", " [изображение] ", safe["content_html"])
            content_text = unescape(re.sub(r"<[^>]+>", " ", content_text))
            content_text = " ".join(content_text.split())[:12_000]
            items.append({
                "id": int(task.task_id),
                "task_number": int(task.task_number),
                "course_id": task.course_id,
                "source_name": task.source_name or "",
                "source_year": task.source_year,
                "answer_type": safe["answer_type"],
                "content_text": content_text,
            })
            if len(items) == 20:
                break
        return jsonify({"success": True, "items": items})

    bindings = (
        SandboxSkillTaskBinding.query
        .order_by(SandboxSkillTaskBinding.verified_at.desc(), SandboxSkillTaskBinding.id.desc())
        .limit(100)
        .all()
    )
    items = []
    for binding in bindings:
        task = binding.task
        items.append({
            "id": int(binding.id),
            "skill_id": int(binding.skill_id),
            "skill_title": binding.skill.title if binding.skill else "Удалённый навык",
            "task_id": int(binding.task_id),
            "task_number": int(task.task_number) if task else None,
            "is_active": bool(binding.is_active),
            "is_current": bool(
                binding.is_active and task and task_fingerprint(task) == binding.task_fingerprint
                and checker_is_available(task)
            ),
            "source_reference": binding.source_reference,
            "verified_at": binding.verified_at.isoformat() if binding.verified_at else None,
        })
    return jsonify({"success": True, "items": items})


@sandbox_bp.post("/sandbox/api/admin/skill-bindings/<int:binding_id>/deactivate")
@login_required
@limiter.limit("30 per hour")
def deactivate_skill_binding(binding_id: int):
    _require_skill_curator()
    binding = db.session.get(SandboxSkillTaskBinding, binding_id)
    if binding is None:
        return _api_error("Связь не найдена.", 404)
    if not binding.is_active:
        return jsonify({"success": True, "already_inactive": True})
    binding.is_active = False
    db.session.commit()
    current_app.logger.info(
        "Sandbox skill-task binding deactivated: binding_id=%s actor_user_id=%s",
        binding.id,
        current_user.id,
    )
    return jsonify({"success": True, "binding_id": int(binding.id), "is_active": False})


@sandbox_bp.get("/sandbox/shared/<int:workspace_id>")
@login_required
def shared_workspace(workspace_id: int):
    item, capability = _accessible_workspace(workspace_id)
    if capability == "owner":
        return redirect(url_for("personal_sandbox.workspace", workspace_id=item.id))
    session_id = str(request.args.get("session_id") or "")
    access_session = active_access_session(item, current_user)
    collaborative = bool(capability == "editor" and access_session and access_session.id == session_id)
    audit_workspace_view(item, current_user.id) if not collaborative else db.session.commit()
    if collaborative:
        from app.sandbox.collaboration_service import _audit
        _audit(item, current_user.id, "collaboration_joined", session_id=access_session.id)
        db.session.commit()
    owner = item.owner
    return render_template(
        "sandbox/trainer.html",
        room_mode=False,
        homework_mode=False,
        review_mode=False,
        sandbox_mode=True,
        sandbox_readonly=not collaborative,
        sandbox_is_staff=True,
        sandbox_viewer_role=staff_role(current_user) or "teacher",
        sandbox_workspace=item,
        sandbox_workspace_id=item.id,
        sandbox_workspace_name=item.name,
        sandbox_owner_name=owner.username if owner else "Ученик",
        sandbox_document=item.document_state,
        sandbox_version=item.document_version,
        sandbox_initial_page_id=(item.document_state or {}).get("active_page_id"),
        sandbox_page_states={},
        sandbox_collaboration_expires_at=access_session.expires_at.isoformat() if collaborative and access_session else None,
        lesson_id=None,
        lesson=None,
        classwork_tasks=[],
        tasks_json="[]",
        is_studio_teacher=False,
        room_os_code="",
        room_student_notes="",
        studio_state={},
        pocket_os_enabled=False,
    )


@sandbox_bp.post("/sandbox/shared/<int:workspace_id>/access-request")
@login_required
@limiter.limit("10 per hour")
def request_shared_workspace_access(workspace_id: int):
    item, capability = _accessible_workspace(workspace_id)
    if capability == "owner":
        return _api_error("Владелец не запрашивает доступ к своему пространству.", 400)
    payload = request.get_json(silent=True) or {}
    try:
        access_request, created = create_access_request(item, current_user, payload.get("message"))
    except LookupError as error:
        return _api_error(str(error), 403)
    except CollaborationInputError as error:
        return _api_error(str(error), 400)
    if created:
        _emit_sandbox_user_event([item.owner_user_id], "workspace_access_request", {
            "workspace_id": item.id,
            "request_id": access_request.id,
        })
    active = active_access_session(item, current_user)
    return jsonify({
        "success": True,
        "created": created,
        "request_id": access_request.id if access_request else None,
        "already_active": bool(active),
    }), 201 if created else 200


@sandbox_bp.get("/sandbox/api/workspaces/<int:workspace_id>/collaboration")
@login_required
def collaboration_state(workspace_id: int):
    item = _owned_workspace(workspace_id)
    return jsonify({"success": True, **owner_collaboration_state(item)})


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/access-requests/<request_id>/resolve")
@login_required
@limiter.limit("30 per hour")
def resolve_workspace_access_request(workspace_id: int, request_id: str):
    owner_id = _require_student()
    item = SandboxWorkspace.query.filter_by(id=int(workspace_id), owner_user_id=owner_id).filter(
        SandboxWorkspace.deleted_at.is_(None),
        SandboxWorkspace.archived_at.is_(None),
    ).with_for_update().first_or_404()
    payload = request.get_json(silent=True) or {}
    try:
        access_request, session = resolve_access_request(item, owner_id, request_id, str(payload.get("decision") or ""))
    except LookupError as error:
        return _api_error(str(error), 404)
    except CollaborationInputError as error:
        return _api_error(str(error), 409)
    if session:
        _emit_sandbox_user_event([session.participant_user_id], "workspace_access_approved", {
            "workspace_id": item.id,
            "session_id": session.id,
            "href": f"/sandbox/shared/{item.id}?session_id={session.id}",
            "expires_at": session.expires_at.isoformat(),
        })
    return jsonify({
        "success": True,
        "request_id": access_request.id,
        "decision": access_request.status,
        "session_id": session.id if session else None,
        "expires_at": session.expires_at.isoformat() if session else None,
    })


@sandbox_bp.post("/sandbox/api/workspaces/<int:workspace_id>/collaboration-sessions/<session_id>/revoke")
@login_required
@limiter.limit("30 per hour")
def revoke_workspace_access(workspace_id: int, session_id: str):
    owner_id = _require_student()
    item = _owned_workspace(workspace_id)
    session = SandboxWorkspaceCollaborationSession.query.filter_by(
        id=str(session_id), workspace_id=item.id, owner_user_id=owner_id, status="active",
    ).first_or_404()
    end_collaboration_session(session, owner_id, revoked=True)
    _emit_sandbox_user_event([session.participant_user_id], "workspace_access_revoked", {
        "workspace_id": item.id,
        "session_id": session.id,
        "href": f"/sandbox/shared/{item.id}",
    })
    return jsonify({"success": True, "revoked": True})


@sandbox_bp.post("/sandbox/api/staff/collaboration-sessions/<session_id>/close")
@login_required
@limiter.limit("30 per hour")
def close_staff_collaboration_session(session_id: str):
    session = SandboxWorkspaceCollaborationSession.query.filter_by(id=str(session_id), status="active").first_or_404()
    if int(current_user.id) not in {int(session.owner_user_id), int(session.participant_user_id)}:
        abort(404)
    if int(current_user.id) == int(session.participant_user_id) and not staff_can_view(current_user, session.workspace):
        abort(404)
    end_collaboration_session(session, current_user.id)
    other_user_id = session.owner_user_id if current_user.id == session.participant_user_id else session.participant_user_id
    _emit_sandbox_user_event([other_user_id], "workspace_session_closed", {
        "workspace_id": session.workspace_id,
        "session_id": session.id,
    })
    return jsonify({"success": True, "closed": True})


@sandbox_bp.get("/sandbox/api/staff/collaboration-sessions")
@login_required
def staff_collaboration_sessions():
    if not staff_role(current_user):
        abort(403)
    return jsonify({"success": True, "sessions": staff_active_sessions(current_user)})


@sandbox_bp.get("/sandbox/api/shared/workspaces/<int:workspace_id>/whiteboard")
@login_required
def shared_whiteboard_get(workspace_id: int):
    item, capability = _accessible_workspace(workspace_id)
    if capability == "owner":
        abort(404)
    if capability in {"viewer", "editor"}:
        audit_workspace_view(item, current_user.id)
    return jsonify({
        "workspace_id": item.id,
        "version": int(item.document_version or 0),
        "document": item.document_state,
        "permissions": {"role": "teacher", "can_edit": capability == "editor", "can_present": False},
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    })


@sandbox_bp.get("/sandbox/api/shared/workspaces/<int:workspace_id>/pages/<page_id>/state")
@login_required
def shared_page_state_get(workspace_id: int, page_id: str):
    item, capability = _accessible_workspace(workspace_id)
    if capability == "owner":
        abort(404)
    if capability in {"viewer", "editor"}:
        audit_workspace_view(item, current_user.id)
    try:
        result = load_page_state(workspace_id, item.owner_user_id, page_id)
    except LookupError:
        return _api_error("Страница не найдена.", 404)
    return jsonify(result)
