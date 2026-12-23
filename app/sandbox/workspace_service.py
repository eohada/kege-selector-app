from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from threading import RLock
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import flag_modified

from app.lessons.whiteboard_service import (
    WhiteboardConflict,
    WhiteboardOperationError,
    apply_operation,
    default_document,
    normalize_document,
    validate_operation_permissions,
)
from app.models import db, moscow_now
from app.sandbox.models import (
    SandboxWorkspaceAsset,
    SandboxWorkspace,
    SandboxWorkspaceOperation,
    SandboxWorkspacePageState,
)

MAX_OPERATION_BATCH = 100
MAX_OPERATION_BYTES = 128 * 1024
MAX_PAGE_STATE_BYTES = 750 * 1024
_workspace_locks: dict[int, RLock] = {}


class SandboxInputError(ValueError):
    pass


class SandboxDocumentConflict(Exception):
    def __init__(self, version: int, document: dict):
        self.version = version
        self.document = document
        super().__init__("Рабочее пространство изменено в другой вкладке")


def _new_document() -> dict:
    document = default_document()
    first_page = document["pages"][0]
    first_page["title"] = "Страница 1"
    first_page["order"] = 0
    document["pages"] = [first_page]
    document["active_page_id"] = first_page["id"]
    document["presentation"]["page_id"] = first_page["id"]
    document["presentation"]["follow"] = False
    document["presentation"]["mode"] = "edit"
    return document


def _safe_name(value: object) -> str:
    name = " ".join(str(value or "").split()).strip()
    if not name:
        raise SandboxInputError("Укажите название пространства.")
    if len(name) > 120:
        raise SandboxInputError("Название должно быть короче 120 символов.")
    return name


def create_workspace(owner_user_id: int, name: object) -> SandboxWorkspace:
    workspace = SandboxWorkspace(
        owner_user_id=int(owner_user_id),
        name=_safe_name(name),
        document_state=_new_document(),
        document_version=0,
    )
    db.session.add(workspace)
    db.session.commit()
    return workspace


def rename_workspace(workspace: SandboxWorkspace, name: object) -> SandboxWorkspace:
    workspace.name = _safe_name(name)
    workspace.updated_at = moscow_now()
    db.session.commit()
    return workspace


def duplicate_workspace(source: SandboxWorkspace, owner_user_id: int) -> SandboxWorkspace:
    document = normalize_document(copy.deepcopy(source.document_state))
    page_ids = {page["id"]: f"page-{uuid4().hex[:12]}" for page in document["pages"]}
    object_ids = {
        item["id"]: f"object-{uuid4().hex[:12]}"
        for page in document["pages"]
        for item in (page.get("objects") or [])
    }
    for page in document["pages"]:
        page["id"] = page_ids[page["id"]]
        for item in page.get("objects") or []:
            item["id"] = object_ids[item["id"]]
            data = item.get("data")
            if isinstance(data, dict) and data.get("frame_id") in object_ids:
                data["frame_id"] = object_ids[data["frame_id"]]
    document["active_page_id"] = page_ids.get(document.get("active_page_id"), document["pages"][0]["id"])
    document["presentation"]["page_id"] = document["active_page_id"]
    document["presentation"].setdefault("control", {})["allowed_page_ids"] = []
    document["presentation"]["control"]["locked_page_ids"] = []
    document["presentation"]["follow"] = False

    duplicate = SandboxWorkspace(
        owner_user_id=int(owner_user_id),
        name=_safe_name(f"{source.name} — копия"[:120]),
        document_state=document,
        document_version=0,
    )
    db.session.add(duplicate)
    db.session.flush()
    source_assets = SandboxWorkspaceAsset.query.filter_by(workspace_id=source.id).all()
    asset_ids = {asset.id: str(uuid4()) for asset in source_assets}
    for asset in source_assets:
        db.session.add(SandboxWorkspaceAsset(
            id=asset_ids[asset.id],
            workspace_id=duplicate.id,
            owner_user_id=int(owner_user_id),
            storage_key=asset.storage_key,
            original_name=asset.original_name,
            mime_type=asset.mime_type,
            byte_size=asset.byte_size,
            created_by_user_id=int(owner_user_id),
        ))
    for page in document["pages"]:
        for item in page.get("objects") or []:
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            old_asset_id = data.get("asset_id")
            if old_asset_id in asset_ids:
                new_asset_id = asset_ids[old_asset_id]
                data["asset_id"] = new_asset_id
                data["url"] = f"/sandbox/workspaces/{duplicate.id}/assets/{new_asset_id}"
    flag_modified(duplicate, "document_state")
    source_states = SandboxWorkspacePageState.query.filter(
        SandboxWorkspacePageState.workspace_id == source.id,
        SandboxWorkspacePageState.page_id.in_(list(page_ids)),
    ).all()
    for page_state in source_states:
        db.session.add(SandboxWorkspacePageState(
            workspace_id=duplicate.id,
            page_id=page_ids[page_state.page_id],
            state=copy.deepcopy(page_state.state),
            version=0,
        ))
    db.session.commit()
    return duplicate


def validate_sandbox_operation(document: dict, operation: dict) -> None:
    """Restrict the shared BooCanvas operation engine to personal-workspace semantics."""
    operation_type = str(operation.get("type") or "")
    allowed = {
        "page.create", "page.rename", "page.delete", "page.activate", "page.import",
        "page.duplicate", "page.reorder",
        "settings.update", "object.create", "object.update", "object.delete",
        "object.duplicate", "object.batch", "object.lock", "presentation.update",
    }
    if operation_type not in allowed:
        raise WhiteboardOperationError("Операция недоступна в личном пространстве")
    pages = document.get("pages") or []
    page_ids = {str(page.get("id")) for page in pages}
    if operation_type == "page.create":
        requested_id = str(operation.get("page_id") or "").strip()
        if requested_id and (len(requested_id) > 64 or requested_id in page_ids):
            raise WhiteboardOperationError("Некорректный идентификатор новой страницы")
    if operation_type == "page.duplicate":
        source_page_id = str(operation.get("source_page_id") or "").strip()
        page_id = str(operation.get("page_id") or "").strip()
        if source_page_id not in page_ids:
            raise WhiteboardOperationError("Страница для копирования не найдена")
        if not page_id or len(page_id) > 64 or page_id in page_ids:
            raise WhiteboardOperationError("Некорректный идентификатор копии страницы")
        source = next(page for page in pages if str(page.get("id")) == source_page_id)
        source_object_ids = [str(item.get("id") or "") for item in source.get("objects") or []]
        object_id_map = operation.get("object_id_map")
        if not isinstance(object_id_map, dict) or set(object_id_map) != set(source_object_ids):
            raise WhiteboardOperationError("Не удалось подготовить копию объектов страницы")
        mapped_ids = [str(object_id_map.get(object_id) or "").strip() for object_id in source_object_ids]
        all_object_ids = {
            str(item.get("id"))
            for page in pages
            for item in page.get("objects") or []
        }
        if (
            any(not object_id or len(object_id) > 64 or object_id in all_object_ids for object_id in mapped_ids)
            or len(mapped_ids) != len(set(mapped_ids))
        ):
            raise WhiteboardOperationError("Некорректные идентификаторы объектов копии")
        title = str(operation.get("title") or "").strip()
        if len(title) > 120:
            raise WhiteboardOperationError("Название страницы слишком длинное")
        return
    if operation_type == "page.reorder":
        page_id = str(operation.get("page_id") or "").strip()
        target_index = operation.get("target_index")
        if page_id not in page_ids or isinstance(target_index, bool) or not isinstance(target_index, int):
            raise WhiteboardOperationError("Некорректный порядок страниц")
        if len(pages) < 2 or target_index < 0 or target_index >= len(pages):
            raise WhiteboardOperationError("Некорректная позиция страницы")
        return
    if operation_type == "presentation.update":
        presentation = operation.get("presentation")
        if not isinstance(presentation, dict) or set(presentation) != {"camera"}:
            raise WhiteboardOperationError("В личном пространстве можно изменять только положение холста")
        camera = presentation.get("camera")
        if not isinstance(camera, dict) or set(camera) - {"pan_x", "pan_y", "scale"}:
            raise WhiteboardOperationError("Некорректные параметры холста")
    # The route checks workspace ownership. Reuse the shared schema/object
    # validation without exposing lesson control operations in personal mode.
    validate_operation_permissions(document, operation, "teacher")


def _operation_payload(operation: dict) -> dict:
    return {key: value for key, value in operation.items() if key != "operation_id"}


def _apply_sandbox_operation(document: dict, operation: dict) -> dict:
    operation_type = str(operation.get("type") or "")
    next_document = normalize_document(document)
    if operation_type == "page.reorder":
        pages = next_document["pages"]
        page_id = str(operation["page_id"])
        page = next(item for item in pages if str(item.get("id")) == page_id)
        pages.remove(page)
        pages.insert(int(operation["target_index"]), page)
        next_document["pages"] = [dict(item, order=index) for index, item in enumerate(pages)]
        return next_document
    if operation_type == "page.duplicate":
        source_page_id = str(operation["source_page_id"])
        source = next(item for item in next_document["pages"] if str(item.get("id")) == source_page_id)
        page_copy = copy.deepcopy(source)
        object_id_map = operation["object_id_map"]
        page_copy["id"] = str(operation["page_id"])
        page_copy["title"] = str(operation.get("title") or f"{source.get('title') or 'Страница'} — копия").strip()[:120]
        page_copy["order"] = len(next_document["pages"])
        for item in page_copy.get("objects") or []:
            original_id = str(item.get("id") or "")
            item["id"] = str(object_id_map[original_id])
            data = item.get("data") if isinstance(item.get("data"), dict) else None
            if data and str(data.get("frame_id") or "") in object_id_map:
                data["frame_id"] = str(object_id_map[data["frame_id"]])
        next_document["pages"].append(page_copy)
        return next_document
    return apply_operation(document, operation)


def _validate_document_assets(workspace_id: int, document: dict) -> None:
    referenced_ids = set()
    for page in document.get("pages") or []:
        for item in page.get("objects") or []:
            if item.get("type") not in {"image", "file"}:
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            asset_id = str(data.get("asset_id") or "")
            if not asset_id:
                raise WhiteboardOperationError("Материал холста должен быть загружен в это рабочее пространство.")
            referenced_ids.add(asset_id)
    if not referenced_ids:
        return
    rows = SandboxWorkspaceAsset.query.filter(
        SandboxWorkspaceAsset.workspace_id == int(workspace_id),
        SandboxWorkspaceAsset.id.in_(referenced_ids),
    ).all()
    assets = {row.id: row for row in rows}
    if set(assets) != referenced_ids:
        raise WhiteboardOperationError("Материал не принадлежит этому рабочему пространству.")
    for page in document.get("pages") or []:
        for item in page.get("objects") or []:
            if item.get("type") not in {"image", "file"}:
                continue
            data = item.get("data") if isinstance(item.get("data"), dict) else {}
            asset = assets[str(data["asset_id"])]
            data.update({
                "name": asset.original_name,
                "url": f"/sandbox/workspaces/{workspace_id}/assets/{asset.id}",
                "mime_type": asset.mime_type,
                "size": asset.byte_size,
            })
            data.pop("data_url", None)
            item["data"] = data


def _restore_import_asset_refs(document: dict, operation: dict) -> None:
    """Preserve Sandbox-owned asset references across the shared import validator."""
    if operation.get("type") != "page.import":
        return
    pages = {str(page.get("id")): page for page in document.get("pages") or []}
    for source_page in operation.get("pages") or []:
        target_page = pages.get(str(source_page.get("id")))
        if not target_page:
            continue
        target_items = {str(item.get("id")): item for item in target_page.get("objects") or []}
        for source_item in source_page.get("objects") or []:
            asset_id = (source_item.get("data") or {}).get("asset_id") if isinstance(source_item.get("data"), dict) else None
            if not asset_id:
                continue
            target_item = target_items.get(str(source_item.get("id")))
            if target_item:
                target_data = target_item.get("data") if isinstance(target_item.get("data"), dict) else {}
                target_data["asset_id"] = str(asset_id)
                target_item["data"] = target_data


def persist_document_operations(
    workspace_id: int,
    owner_user_id: int,
    *,
    base_version: object,
    operations: object,
    client_id: object,
    actor_user_id: int | None = None,
) -> tuple[dict, list[str]]:
    try:
        expected_version = int(base_version)
    except (TypeError, ValueError) as error:
        raise SandboxInputError("Не указана версия документа.") from error
    if expected_version < 0:
        raise SandboxInputError("Некорректная версия документа.")
    if not isinstance(operations, list) or not operations or len(operations) > MAX_OPERATION_BATCH:
        raise SandboxInputError("Некорректный пакет операций.")
    normalized_client_id = str(client_id or "").strip()
    if not 1 <= len(normalized_client_id) <= 96:
        raise SandboxInputError("Некорректный идентификатор клиента.")

    normalized = []
    seen_ids = {}
    for raw in operations:
        if not isinstance(raw, dict):
            raise SandboxInputError("Каждая операция должна быть объектом.")
        operation = dict(raw)
        operation_id = str(operation.get("operation_id") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{8,96}", operation_id):
            raise SandboxInputError("Некорректный идентификатор операции.")
        operation["operation_id"] = operation_id
        operation_type = str(operation.get("type") or "")
        if not 1 <= len(operation_type) <= 64:
            raise SandboxInputError("Некорректный тип операции.")
        try:
            encoded_size = len(json.dumps(operation, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except (TypeError, ValueError) as error:
            raise SandboxInputError("Операция содержит неподдерживаемые данные.") from error
        if encoded_size > MAX_OPERATION_BYTES:
            raise SandboxInputError("Операция слишком велика.")
        prior = seen_ids.get(operation_id)
        if prior is not None and prior != _operation_payload(operation):
            raise SandboxInputError("Идентификатор операции повторно использован с другими данными.")
        seen_ids[operation_id] = _operation_payload(operation)
        if prior is None:
            normalized.append(operation)

    lock = _workspace_locks.setdefault(int(workspace_id), RLock())
    with lock:
        workspace = (
            db.session.execute(
                select(SandboxWorkspace)
                .where(
                    SandboxWorkspace.id == int(workspace_id),
                    SandboxWorkspace.owner_user_id == int(owner_user_id),
                    SandboxWorkspace.deleted_at.is_(None),
                )
                .with_for_update()
            )
            .scalar_one_or_none()
        )
        if workspace is None:
            raise LookupError("Пространство не найдено.")

        ids = [item["operation_id"] for item in normalized]
        existing_rows = (
            SandboxWorkspaceOperation.query
            .filter(
                SandboxWorkspaceOperation.workspace_id == workspace.id,
                SandboxWorkspaceOperation.operation_id.in_(ids),
            )
            .all()
        ) if ids else []
        existing = {row.operation_id: row for row in existing_rows}
        for operation in normalized:
            row = existing.get(operation["operation_id"])
            if row and row.payload != _operation_payload(operation):
                db.session.rollback()
                raise SandboxInputError("Идентификатор операции повторно использован с другими данными.")
        pending = [item for item in normalized if item["operation_id"] not in existing]
        current_version = int(workspace.document_version or 0)
        if expected_version != current_version and pending:
            conflict_document = normalize_document(workspace.document_state)
            conflict_version = current_version
            db.session.rollback()
            raise SandboxDocumentConflict(conflict_version, conflict_document)

        document = normalize_document(workspace.document_state)
        accepted = [operation["operation_id"] for operation in normalized if operation["operation_id"] in existing]
        try:
            for operation in pending:
                validate_sandbox_operation(document, operation)
                if operation["type"] == "page.duplicate":
                    source_state = SandboxWorkspacePageState.query.filter_by(
                        workspace_id=workspace.id,
                        page_id=str(operation["source_page_id"]),
                    ).with_for_update().first()
                    document = _apply_sandbox_operation(document, operation)
                    if source_state is not None:
                        db.session.add(SandboxWorkspacePageState(
                            workspace_id=workspace.id,
                            page_id=str(operation["page_id"]),
                            state=copy.deepcopy(source_state.state),
                            version=0,
                            last_saved_by_user_id=int(actor_user_id if actor_user_id is not None else owner_user_id),
                        ))
                else:
                    deleted_page_id = str(operation.get("page_id") or document.get("active_page_id") or "")
                    document = _apply_sandbox_operation(document, operation)
                    if operation["type"] == "page.delete":
                        SandboxWorkspacePageState.query.filter_by(
                            workspace_id=workspace.id,
                            page_id=deleted_page_id,
                        ).delete(synchronize_session=False)
                _restore_import_asset_refs(document, operation)
                current_version += 1
                db.session.add(SandboxWorkspaceOperation(
                    workspace_id=workspace.id,
                    operation_id=operation["operation_id"],
                    version=current_version,
                    actor_user_id=int(actor_user_id if actor_user_id is not None else owner_user_id),
                    operation_type=str(operation["type"])[:64],
                    payload=_operation_payload(operation),
                    created_at=moscow_now(),
                ))
                accepted.append(operation["operation_id"])
            _validate_document_assets(workspace.id, document)
            encoded_document = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(encoded_document) > 8 * 1024 * 1024:
                raise SandboxInputError("Документ достиг технического предела размера.")
            workspace.document_state = document
            workspace.document_version = current_version
            workspace.updated_at = moscow_now()
            db.session.commit()
        except (WhiteboardOperationError, SandboxInputError):
            db.session.rollback()
            raise
        except Exception:
            db.session.rollback()
            raise
        return {
            "workspace_id": workspace.id,
            "version": current_version,
            "document": document,
            "updated_at": workspace.updated_at.isoformat() if workspace.updated_at else None,
        }, accepted


_SAFE_OVERLAY_PAGE_ID_RE = re.compile(r"^page[_-][a-zA-Z0-9_-]{1,50}$")


def is_allowed_workspace_page_id(document_state: object, page_id: str) -> bool:
    """Return True if page_id belongs to the workspace document, canvas overlay, or valid overlay slug."""
    if not isinstance(page_id, str):
        return False
    pid = page_id.strip()
    if not pid or len(pid) > 64:
        return False
    doc = document_state if isinstance(document_state, dict) else {}
    try:
        for page in normalize_document(doc)["pages"]:
            if str(page.get("id")) == pid:
                return True
    except Exception:
        pass
    overlay = doc.get("canvas_overlay")
    if isinstance(overlay, dict):
        for page in (overlay.get("pages") or []):
            if isinstance(page, dict) and str(page.get("id")) == pid:
                return True
    return bool(_SAFE_OVERLAY_PAGE_ID_RE.fullmatch(pid))


def load_page_state(workspace_id: int, owner_user_id: int, page_id: str) -> dict:
    workspace = SandboxWorkspace.query.filter_by(
        id=int(workspace_id),
        owner_user_id=int(owner_user_id),
    ).filter(SandboxWorkspace.deleted_at.is_(None)).first()
    if workspace is None:
        raise LookupError("Пространство не найдено.")
    if not is_allowed_workspace_page_id(workspace.document_state, page_id):
        raise LookupError("Страница не найдена.")
    state = SandboxWorkspacePageState.query.filter_by(workspace_id=workspace.id, page_id=page_id).first()
    return {
        "page_id": page_id,
        "version": int(state.version or 0) if state else 0,
        "state": state.state if state and isinstance(state.state, dict) else {},
    }


def save_page_state(
    workspace_id: int,
    owner_user_id: int,
    actor_user_id: int,
    page_id: object,
    expected_version: object,
    state_value: object,
) -> dict:
    page_id = str(page_id or "").strip()
    if not 1 <= len(page_id) <= 64:
        raise SandboxInputError("Некорректная страница.")
    if not isinstance(state_value, dict):
        raise SandboxInputError("Состояние страницы должно быть объектом.")
    try:
        encoded_size = len(json.dumps(state_value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        expected = int(expected_version)
    except (TypeError, ValueError) as error:
        raise SandboxInputError("Некорректная версия или содержимое страницы.") from error
    if encoded_size > MAX_PAGE_STATE_BYTES:
        raise SandboxInputError("Состояние страницы слишком велико.")
    if expected < 0:
        raise SandboxInputError("Некорректная версия страницы.")

    lock = _workspace_locks.setdefault(int(workspace_id), RLock())
    with lock:
        workspace = (
            db.session.execute(
                select(SandboxWorkspace)
                .where(
                    SandboxWorkspace.id == int(workspace_id),
                    SandboxWorkspace.owner_user_id == int(owner_user_id),
                    SandboxWorkspace.deleted_at.is_(None),
                )
                .with_for_update()
            )
            .scalar_one_or_none()
        )
        if workspace is None:
            raise LookupError("Пространство не найдено.")
        if not is_allowed_workspace_page_id(workspace.document_state, page_id):
            raise LookupError("Страница не найдена.")
        page_state = (
            db.session.execute(
                select(SandboxWorkspacePageState)
                .where(
                    SandboxWorkspacePageState.workspace_id == workspace.id,
                    SandboxWorkspacePageState.page_id == page_id,
                )
                .with_for_update()
            )
            .scalar_one_or_none()
        )
        actual = int(page_state.version or 0) if page_state else 0
        if actual != expected:
            db.session.rollback()
            raise SandboxDocumentConflict(actual, {"state": page_state.state if page_state else {}})
        if page_state is None:
            page_state = SandboxWorkspacePageState(
                workspace_id=workspace.id,
                page_id=page_id,
                state=state_value,
                version=1,
                last_saved_by_user_id=int(actor_user_id),
            )
            db.session.add(page_state)
        else:
            page_state.state = state_value
            page_state.version = actual + 1
            page_state.last_saved_by_user_id = int(actor_user_id)
            page_state.updated_at = moscow_now()
        workspace.updated_at = moscow_now()
        try:
            db.session.commit()
        except IntegrityError as error:
            db.session.rollback()
            raise SandboxDocumentConflict(0, {"state": {}}) from error
        return {"page_id": page_id, "version": int(page_state.version), "state": page_state.state}
