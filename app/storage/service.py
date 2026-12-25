"""Student Mini-Storage Service (zero DB migrations, v3.23.0).

Stores per-student folder trees, renamed display labels, notes, pinned flags,
and asset links inside `SystemSettings['student_storage_v1:<student_user_id>']`,
backed by existing `MaterialAsset` rows and persistent `/app/uploads`.
"""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from typing import Any

from flask import current_app
from werkzeug.utils import secure_filename

from app.models import MaterialAsset, Student, SystemSetting, User, UserProfile, db
from app.uploads.service import save_uploaded_file
from app.utils.qa_visibility import (
    QA_MODE_ALL,
    QA_MODE_QA,
    QA_MODE_REAL,
    get_qa_visibility_mode,
)
from app.utils.relationship_scope import can_user_access_student, get_student_user_ids_for_tutor
from core.db_models import utc_now

logger = logging.getLogger(__name__)

STORAGE_KEY_PREFIX = "student_storage_v1:"
MAX_STORAGE_FILE_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_TEXT_PREVIEW_BYTES = 256 * 1024  # 256 KB

ALLOWED_STORAGE_EXTS: frozenset[str] = frozenset({
    "pdf", "png", "jpg", "jpeg", "gif", "webp", "svg",
    "txt", "md", "csv", "json", "py",
    "doc", "docx", "xls", "xlsx", "ppt", "pptx",
    "zip", "rar", "7z", "html", "htm", "mp3", "mp4",
})

# Strictly safe formats allowed for inline rendering inside the site preview lightbox.
# Active web formats (.html, .htm, .svg) MUST ALWAYS be served as attachment + nosniff.
INLINE_SAFE_EXTS: frozenset[str] = frozenset({
    "pdf", "png", "jpg", "jpeg", "gif", "webp",
    "txt", "md", "csv", "json", "py",
})
FORCED_ATTACHMENT_EXTS: frozenset[str] = frozenset({"html", "htm", "svg"})
TEXT_PREVIEW_EXTS: frozenset[str] = frozenset({"txt", "md", "csv", "json", "py"})

FOLDER_COLORS: frozenset[str] = frozenset({"indigo", "emerald", "amber", "rose", "blue", "slate"})


def _storage_setting_key(student_user_id: int) -> str:
    return f"{STORAGE_KEY_PREFIX}{int(student_user_id)}"


def _now_iso() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


_NON_STUDENT_ROLES: frozenset[str] = frozenset({
    "creator", "chief_admin", "admin", "tutor", "teacher",
    "parent", "designer", "auditor", "tester", "chief_tester", "moderator",
})
_QA_NAME_RE = re.compile(
    r"(?:^qa[_\-\s]|^rqa[_\-\s]|^demo(?:[_\-\s]|$)|synthetic|qa\s*board|\(qa\)|qa_pool|qa_temp)",
    re.IGNORECASE,
)
_AVATAR_PALETTE: tuple[str, ...] = (
    "#4f46e5", "#059669", "#2563eb", "#7c3aed",
    "#0891b2", "#d97706", "#e11d48", "#475569",
)


def _is_qa_student_account(user: User, student: Student | None = None) -> bool:
    if bool(getattr(user, "is_qa_pool", False)) or bool(getattr(user, "is_demo_user", False)):
        return True
    uname = str(getattr(user, "username", "") or "")
    sname = str(getattr(student, "name", "") or "")
    ufull = str(getattr(user, "full_name", "") or "")
    for val in (uname, sname, ufull):
        if val and _QA_NAME_RE.search(val):
            return True
    return False


def _is_strictly_student_user(user: User) -> bool:
    role = str(getattr(user, "role", "") or "").strip().lower()
    if role in _NON_STUDENT_ROLES:
        return False
    if role and role != "student":
        return False
    # Also guard via helper methods if user has elevated role bindings
    for meth in ("is_creator", "is_admin", "is_tutor"):
        fn = getattr(user, meth, None)
        if callable(fn):
            try:
                if fn():
                    return False
            except Exception:
                pass
    return True


def _initials_for(name: str) -> str:
    parts = [p for p in str(name or "").strip().split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    if parts:
        return parts[0][:2].upper()
    return "У"


def _avatar_color_for(user_id: int) -> str:
    return _AVATAR_PALETTE[abs(int(user_id)) % len(_AVATAR_PALETTE)]


def _default_storage_doc() -> dict[str, Any]:
    now = _now_iso()
    return {
        "folders": [
            {
                "id": "fld_guides",
                "name": "Памятки и формулы",
                "color": "indigo",
                "icon": "ph-book-open-text",
                "order": 0,
                "created_at": now,
            },
            {
                "id": "fld_notes",
                "name": "Конспекты",
                "color": "emerald",
                "icon": "ph-note-pencil",
                "order": 1,
                "created_at": now,
            },
        ],
        "items": {},
    }


def _file_ext(filename: str | None) -> str:
    return os.path.splitext(str(filename or ""))[1].lower().lstrip(".")


def _format_bytes(num: int | None) -> str:
    val = int(num or 0)
    if val < 1024:
        return f"{val} Б"
    if val < 1024 * 1024:
        return f"{val / 1024:.1f} КБ"
    return f"{val / (1024 * 1024):.1f} МБ"


def _actor_is_admin_or_creator(user: Any) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").lower()
    return role in {"creator", "chief_admin", "admin"} or bool(
        (callable(getattr(user, "is_creator", None)) and user.is_creator())
        or (callable(getattr(user, "is_admin", None)) and user.is_admin())
    )


def _actor_is_teacher(user: Any) -> bool:
    if not user:
        return False
    role = str(getattr(user, "role", "") or "").lower()
    return role in {"creator", "chief_admin", "admin", "tutor", "teacher"} or bool(
        (callable(getattr(user, "is_tutor", None)) and user.is_tutor())
        or (callable(getattr(user, "is_creator", None)) and user.is_creator())
        or (callable(getattr(user, "is_admin", None)) and user.is_admin())
    )


def can_access_student_storage(actor: Any, student_user_id: int) -> bool:
    """Only the student themselves, their linked teacher/tutor, or admin/creator."""
    if not actor or not getattr(actor, "is_authenticated", False):
        return False
    try:
        sid = int(student_user_id)
    except (TypeError, ValueError):
        return False
    if int(actor.id) == sid:
        return True
    if _actor_is_admin_or_creator(actor):
        return True
    if _actor_is_teacher(actor):
        return bool(can_user_access_student(actor, student_user_id=sid))
    return False


def _load_doc(student_user_id: int, *, for_update: bool = False) -> tuple[SystemSetting | None, dict[str, Any]]:
    key = _storage_setting_key(student_user_id)
    q = SystemSetting.query.filter_by(setting_key=key)
    if for_update:
        try:
            q = q.with_for_update()
        except Exception:
            pass
    row = q.first()
    if row is None or not row.setting_value:
        return row, _default_storage_doc()
    try:
        parsed = json.loads(row.setting_value) if isinstance(row.setting_value, str) else row.setting_value
    except Exception:
        return row, _default_storage_doc()
    if not isinstance(parsed, dict):
        return row, _default_storage_doc()
    doc = dict(parsed)
    if not isinstance(doc.get("folders"), list):
        doc["folders"] = _default_storage_doc()["folders"]
    if not isinstance(doc.get("items"), dict):
        doc["items"] = {}
    return row, doc


def _save_doc(student_user_id: int, row: SystemSetting | None, doc: dict[str, Any]) -> None:
    key = _storage_setting_key(student_user_id)
    encoded = json.dumps(doc, ensure_ascii=False)
    if row is None:
        row = SystemSetting(setting_key=key, setting_value=encoded)
        db.session.add(row)
    else:
        row.setting_value = encoded
    db.session.commit()


def _serialize_item(item_id: str, raw: dict[str, Any], assets_map: dict[int, MaterialAsset]) -> dict[str, Any] | None:
    kind = str(raw.get("kind") or "file")
    if kind == "note":
        return {
            "id": item_id,
            "kind": "note",
            "asset_id": None,
            "folder_id": raw.get("folder_id") or "",
            "display_name": str(raw.get("title") or "Заметка"),
            "title": str(raw.get("title") or "Заметка"),
            "content": str(raw.get("content") or ""),
            "note": str(raw.get("content") or "")[:160],
            "ext": "note",
            "can_inline": False,
            "can_text_preview": False,
            "file_size": len(str(raw.get("content") or "").encode("utf-8")),
            "formatted_size": _format_bytes(len(str(raw.get("content") or "").encode("utf-8"))),
            "source": str(raw.get("source") or "student"),
            "shared_by_name": str(raw.get("shared_by_name") or ""),
            "pinned": bool(raw.get("pinned", False)),
            "added_at": str(raw.get("updated_at") or raw.get("added_at") or ""),
            "preview_url": None,
            "download_url": None,
        }

    aid = raw.get("asset_id")
    try:
        aid_int = int(aid)
    except (TypeError, ValueError):
        return None
    asset = assets_map.get(aid_int)
    if not asset or not asset.is_active:
        return None
    ext = _file_ext(asset.file_name or asset.title)
    can_inline = ext in INLINE_SAFE_EXTS and ext not in FORCED_ATTACHMENT_EXTS
    return {
        "id": item_id,
        "kind": "file",
        "asset_id": aid_int,
        "folder_id": raw.get("folder_id") or "",
        "display_name": str(raw.get("display_name") or asset.title or asset.file_name),
        "file_name": asset.file_name,
        "note": str(raw.get("note") or ""),
        "ext": ext or "file",
        "mime": asset.file_mime or "",
        "can_inline": can_inline,
        "can_text_preview": ext in TEXT_PREVIEW_EXTS,
        "file_size": int(asset.file_size or 0),
        "formatted_size": _format_bytes(asset.file_size),
        "source": str(raw.get("source") or "student"),
        "shared_by_user_id": raw.get("shared_by_user_id"),
        "shared_by_name": str(raw.get("shared_by_name") or ""),
        "pinned": bool(raw.get("pinned", False)),
        "added_at": str(raw.get("added_at") or (asset.created_at.isoformat() if asset.created_at else "")),
        "preview_url": f"/files/library/{aid_int}?inline=1" if can_inline else None,
        "download_url": f"/files/library/{aid_int}?download=1",
        "text_preview_url": f"/storage/api/file/{aid_int}/text-preview" if ext in TEXT_PREVIEW_EXTS else None,
    }


def get_storage_state(student_user_id: int) -> dict[str, Any]:
    row, doc = _load_doc(student_user_id, for_update=False)
    if row is None:
        # Soft-persist starter folders on first visit
        try:
            _save_doc(student_user_id, None, doc)
        except Exception:
            db.session.rollback()

    raw_items = doc.get("items") or {}
    asset_ids = []
    for v in raw_items.values():
        if isinstance(v, dict) and v.get("kind", "file") == "file" and v.get("asset_id") is not None:
            try:
                asset_ids.append(int(v["asset_id"]))
            except (TypeError, ValueError):
                pass
    assets_map: dict[int, MaterialAsset] = {}
    if asset_ids:
        for a in MaterialAsset.query.filter(MaterialAsset.asset_id.in_(asset_ids)).all():
            assets_map[a.asset_id] = a

    items = []
    folder_counts: dict[str, int] = {}
    for item_id, raw in raw_items.items():
        if not isinstance(raw, dict):
            continue
        ser = _serialize_item(item_id, raw, assets_map)
        if not ser:
            continue
        items.append(ser)
        fid = ser["folder_id"]
        if fid:
            folder_counts[fid] = folder_counts.get(fid, 0) + 1

    items.sort(key=lambda x: (0 if x.get("pinned") else 1, x.get("added_at") or ""), reverse=False)
    items.sort(key=lambda x: x.get("added_at") or "", reverse=True)
    items.sort(key=lambda x: 0 if x.get("pinned") else 1)

    folders = []
    for f in sorted(doc.get("folders") or [], key=lambda x: (int(x.get("order", 0)), str(x.get("name") or ""))):
        fid = str(f.get("id") or "")
        if not fid:
            continue
        fname = str(f.get("name") or "Папка")
        fcount = folder_counts.get(fid, 0)
        # Eliminate duplicate "От преподавателя" folder that collides with the system Overview filter.
        if fname.strip().lower() == "от преподавателя" or fid == "fld_teacher":
            if fcount == 0:
                continue
            fname = "Учебные материалы"
        folders.append({
            "id": fid,
            "name": fname,
            "color": str(f.get("color") or "indigo") if str(f.get("color") or "") in FOLDER_COLORS else "indigo",
            "icon": str(f.get("icon") or "ph-folder"),
            "order": int(f.get("order", 0)),
            "count": fcount,
        })

    student_user = db.session.get(User, int(student_user_id))
    return {
        "student_user_id": int(student_user_id),
        "student_name": (getattr(student_user, "full_name", None) or getattr(student_user, "username", "")) if student_user else "",
        "folders": folders,
        "items": items,
        "counts": {
            "all": len(items),
            "teacher": sum(1 for x in items if x["source"] == "teacher"),
            "student": sum(1 for x in items if x["source"] == "student"),
            "pinned": sum(1 for x in items if x["pinned"]),
            "notes": sum(1 for x in items if x["kind"] == "note"),
        },
    }


def create_folder(student_user_id: int, *, name: str, color: str = "indigo", icon: str = "ph-folder") -> dict[str, Any]:
    clean_name = str(name or "").strip()[:60]
    if not clean_name:
        raise ValueError("Название папки не может быть пустым")
    safe_color = color if color in FOLDER_COLORS else "indigo"
    row, doc = _load_doc(student_user_id, for_update=True)
    folder = {
        "id": f"fld_{uuid.uuid4().hex[:10]}",
        "name": clean_name,
        "color": safe_color,
        "icon": str(icon or "ph-folder")[:40],
        "order": len(doc["folders"]),
        "created_at": _now_iso(),
    }
    doc["folders"].append(folder)
    _save_doc(student_user_id, row, doc)
    return folder


def update_folder(student_user_id: int, folder_id: str, *, name: str | None = None, color: str | None = None) -> dict[str, Any] | None:
    row, doc = _load_doc(student_user_id, for_update=True)
    target = next((f for f in doc["folders"] if str(f.get("id")) == str(folder_id)), None)
    if not target:
        return None
    if name is not None:
        clean_name = str(name).strip()[:60]
        if not clean_name:
            raise ValueError("Название папки не может быть пустым")
        target["name"] = clean_name
    if color is not None and color in FOLDER_COLORS:
        target["color"] = color
    _save_doc(student_user_id, row, doc)
    return target


def delete_folder(student_user_id: int, folder_id: str) -> bool:
    row, doc = _load_doc(student_user_id, for_update=True)
    new_folders = [f for f in doc["folders"] if str(f.get("id")) != str(folder_id)]
    if len(new_folders) == len(doc["folders"]):
        return False
    doc["folders"] = new_folders
    # Move files/notes from deleted folder to root (never lose items!)
    for item in doc["items"].values():
        if isinstance(item, dict) and str(item.get("folder_id") or "") == str(folder_id):
            item["folder_id"] = ""
    _save_doc(student_user_id, row, doc)
    return True


def _student_upload_dir(student_user_id: int) -> str:
    return os.path.join(os.path.dirname(current_app.root_path), "uploads", "student_storage", str(int(student_user_id)))


def _resolve_sender_display_name(sender_user: Any) -> str:
    """Return human-readable teacher name, never a raw login like 'eohada'."""
    if sender_user is None:
        return ""
    username = str(getattr(sender_user, "username", None) or "").strip().lower()
    for attr in ("first_name", "full_name"):
        val = str(getattr(sender_user, attr, None) or "").strip()
        if val and val.lower() != username:
            return val
    profile = getattr(sender_user, "profile", None)
    if profile is not None:
        for attr in ("first_name", "full_name"):
            val = str(getattr(profile, attr, None) or "").strip()
            if val and val.lower() != username:
                return val
    return ""


def _send_storage_notification(
    *,
    student_user_id: int,
    sender_user: Any,
    file_name: str,
    folder_name: str,
    note: str,
    asset_id: int,
    item_kind: str = "file",
) -> None:
    try:
        from app.notifications.service import notify_user

        human_sender = _resolve_sender_display_name(sender_user)
        sender_id = getattr(sender_user, "id", None)
        clean_folder = str(folder_name or "").strip()
        if clean_folder.lower() in ("все файлы", "корень", "root"):
            clean_folder = ""
        is_note = str(item_kind or "file").strip().lower() == "note"
        meta: dict[str, Any] = {
            "asset_id": int(asset_id),
            "item_kind": "note" if is_note else "file",
            "sender_name": human_sender,
            "file_name": str(file_name),
            "folder_name": clean_folder,
            "note": str(note or "")[:500],
        }
        if sender_id is not None:
            meta["actor_user_id"] = int(sender_id)
        if human_sender:
            body_text = (
                f"Преподаватель {human_sender} добавил для вас {'заметку' if is_note else 'файл'}: «{file_name}»"
            )
        else:
            body_text = f"Преподаватель добавил для вас {'заметку' if is_note else 'файл'}: «{file_name}»"
        notify_user(
            user_id=int(student_user_id),
            kind="storage_file_shared",
            title="Новая заметка в вашем хранилище" if is_note else "Новый материал в вашем хранилище",
            body=body_text,
            link_url="/storage",
            meta=meta,
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.exception(
            "storage telegram notify failed student_user_id=%s asset_id=%s",
            student_user_id,
            asset_id,
        )
        return

    # Best-effort immediate Celery dispatch (beat recovery stays as fallback)
    try:
        from app.tasks.telegram_dispatch import telegram_delivery_dispatch_task

        telegram_delivery_dispatch_task.delay(limit=20)
    except Exception:
        logger.debug(
            "storage telegram immediate dispatch skipped student_user_id=%s asset_id=%s",
            student_user_id,
            asset_id,
        )


def upload_to_student_storage(
    *,
    actor: Any,
    student_user_id: int,
    file_obj: Any,
    folder_id: str = "",
    display_name: str = "",
    note: str = "",
    notify_telegram: bool = True,
) -> dict[str, Any]:
    if not file_obj or not getattr(file_obj, "filename", ""):
        raise ValueError("Файл не выбран")
    raw_client_name = os.path.basename(str(getattr(file_obj, "filename", "") or "").replace("\\", "/")).strip()
    raw_client_name = re.sub(r"[\x00-\x1f\x7f]", "", raw_client_name)
    base_dir = _student_upload_dir(student_user_id)
    orig_name, abs_path, size_bytes = save_uploaded_file(
        file=file_obj,
        base_folder=base_dir,
        allowed_exts=ALLOWED_STORAGE_EXTS,
        max_bytes=MAX_STORAGE_FILE_BYTES,
    )
    rel_path = os.path.relpath(abs_path, current_app.root_path)
    # Preserve Cyrillic / Unicode display names (secure_filename strips non-ASCII!).
    title = (str(display_name or "").strip() or raw_client_name or orig_name)[:200]
    ext = _file_ext(orig_name)
    mime = getattr(file_obj, "mimetype", None) or ""
    is_teacher_upload = int(actor.id) != int(student_user_id)

    asset = MaterialAsset(
        owner_user_id=int(actor.id),
        title=title,
        description=str(note or "").strip()[:2000] or None,
        tags=[f"storage:{student_user_id}"],
        visibility="private",
        file_name=secure_filename(orig_name) or orig_name,
        file_url=f"/files/library/pending",
        storage_path=rel_path,
        file_mime=mime[:120] or None,
        file_size=size_bytes,
        is_active=True,
    )
    db.session.add(asset)
    db.session.flush()
    asset.file_url = f"/files/library/{asset.asset_id}"

    row, doc = _load_doc(student_user_id, for_update=True)
    target_folder_id = str(folder_id or "")
    if target_folder_id == "fld_teacher":
        target_folder_id = ""
    folder_obj = next((f for f in doc["folders"] if str(f.get("id")) == target_folder_id), None)

    item_id = f"itm_{uuid.uuid4().hex[:12]}"
    actor_name = getattr(actor, "full_name", None) or getattr(actor, "username", None) or ""
    raw_item = {
        "kind": "file",
        "asset_id": asset.asset_id,
        "folder_id": target_folder_id if folder_obj else "",
        "display_name": title,
        "note": str(note or "").strip()[:2000],
        "source": "teacher" if is_teacher_upload else "student",
        "shared_by_user_id": int(actor.id),
        "shared_by_name": str(actor_name),
        "pinned": False,
        "added_at": _now_iso(),
    }
    doc["items"][item_id] = raw_item
    _save_doc(student_user_id, row, doc)

    if is_teacher_upload and notify_telegram:
        _send_storage_notification(
            student_user_id=student_user_id,
            sender_user=actor,
            file_name=title,
            folder_name=folder_obj["name"] if folder_obj else "Все файлы",
            note=raw_item["note"],
            asset_id=asset.asset_id,
        )

    return _serialize_item(item_id, raw_item, {asset.asset_id: asset}) or {"id": item_id, "asset_id": asset.asset_id, "ext": ext}


def share_asset_to_students(
    *,
    actor: Any,
    asset_id: int,
    student_user_ids: list[int],
    folder_id: str = "",
    note: str = "",
    notify_telegram: bool = True,
) -> dict[str, Any]:
    asset = db.session.get(MaterialAsset, int(asset_id))
    if not asset or not asset.is_active:
        raise ValueError("Материал не найден")
    if asset.owner_user_id != actor.id and not _actor_is_admin_or_creator(actor):
        raise PermissionError("Нет прав на отправку этого файла")

    actor_name = getattr(actor, "full_name", None) or getattr(actor, "username", None) or "Преподаватель"
    shared_to = []
    skipped = []
    for raw_sid in student_user_ids:
        try:
            sid = int(raw_sid)
        except (TypeError, ValueError):
            continue
        if not can_access_student_storage(actor, sid):
            skipped.append(sid)
            continue
        row, doc = _load_doc(sid, for_update=True)
        # Avoid duplicate link for the same asset
        existing_key = next(
            (k for k, v in doc["items"].items() if isinstance(v, dict) and v.get("kind", "file") == "file" and int(v.get("asset_id") or 0) == int(asset_id)),
            None,
        )
        target_fid = str(folder_id or "")
        if target_fid == "fld_teacher":
            target_fid = ""
        folder_obj = next((f for f in doc["folders"] if str(f.get("id")) == target_fid), None)

        if existing_key:
            item = doc["items"][existing_key]
            if note:
                item["note"] = str(note).strip()[:2000]
            if folder_obj:
                item["folder_id"] = target_fid
            item["added_at"] = _now_iso()
        else:
            item_id = f"itm_{uuid.uuid4().hex[:12]}"
            doc["items"][item_id] = {
                "kind": "file",
                "asset_id": int(asset_id),
                "folder_id": target_fid if folder_obj else "",
                "display_name": asset.title or asset.file_name,
                "note": str(note or "").strip()[:2000],
                "source": "teacher",
                "shared_by_user_id": int(actor.id),
                "shared_by_name": str(actor_name),
                "pinned": False,
                "added_at": _now_iso(),
            }
        _save_doc(sid, row, doc)
        shared_to.append(sid)
        if notify_telegram:
            _send_storage_notification(
                student_user_id=sid,
                sender_user=actor,
                file_name=asset.title or asset.file_name,
                folder_name=folder_obj["name"] if folder_obj else "Все файлы",
                note=str(note or ""),
                asset_id=int(asset_id),
            )
    return {"shared_to": shared_to, "skipped": skipped}


def create_note(student_user_id: int, *, actor: Any, title: str, content: str, folder_id: str = "") -> dict[str, Any]:
    clean_title = str(title or "").strip()[:160]
    clean_content = str(content or "").strip()[:20_000]
    if not clean_title:
        raise ValueError("Заголовок заметки не может быть пустым")
    row, doc = _load_doc(student_user_id, for_update=True)
    is_teacher = int(actor.id) != int(student_user_id)
    item_id = f"note_{uuid.uuid4().hex[:12]}"
    now = _now_iso()
    raw = {
        "kind": "note",
        "folder_id": str(folder_id or ""),
        "title": clean_title,
        "content": clean_content,
        "source": "teacher" if is_teacher else "student",
        "shared_by_user_id": int(actor.id),
        "shared_by_name": str(getattr(actor, "full_name", None) or getattr(actor, "username", "")),
        "pinned": False,
        "added_at": now,
        "updated_at": now,
    }
    doc["items"][item_id] = raw
    _save_doc(student_user_id, row, doc)
    return _serialize_item(item_id, raw, {}) or raw


def update_note(student_user_id: int, note_id: str, *, title: str | None = None, content: str | None = None, folder_id: str | None = None, pinned: bool | None = None) -> dict[str, Any] | None:
    row, doc = _load_doc(student_user_id, for_update=True)
    raw = doc["items"].get(note_id)
    if not isinstance(raw, dict) or raw.get("kind") != "note":
        return None
    if title is not None:
        clean_title = str(title).strip()[:160]
        if not clean_title:
            raise ValueError("Заголовок заметки не может быть пустым")
        raw["title"] = clean_title
    if content is not None:
        raw["content"] = str(content)[:20_000]
    if folder_id is not None:
        raw["folder_id"] = str(folder_id or "")
    if pinned is not None:
        raw["pinned"] = bool(pinned)
    raw["updated_at"] = _now_iso()
    _save_doc(student_user_id, row, doc)
    return _serialize_item(note_id, raw, {})


def update_item(student_user_id: int, item_id: str, *, display_name: str | None = None, folder_id: str | None = None, note: str | None = None, pinned: bool | None = None) -> dict[str, Any] | None:
    row, doc = _load_doc(student_user_id, for_update=True)
    raw = doc["items"].get(item_id)
    if not isinstance(raw, dict):
        return None
    if display_name is not None:
        clean = str(display_name).strip()[:200]
        if not clean:
            raise ValueError("Название не может быть пустым")
        if raw.get("kind") == "note":
            raw["title"] = clean
        else:
            raw["display_name"] = clean
    if folder_id is not None:
        raw["folder_id"] = str(folder_id or "")
    if note is not None and raw.get("kind") != "note":
        raw["note"] = str(note).strip()[:2000]
    if pinned is not None:
        raw["pinned"] = bool(pinned)
    raw["updated_at"] = _now_iso()
    _save_doc(student_user_id, row, doc)
    assets_map = {}
    if raw.get("kind", "file") == "file" and raw.get("asset_id"):
        a = db.session.get(MaterialAsset, int(raw["asset_id"]))
        if a:
            assets_map[a.asset_id] = a
    return _serialize_item(item_id, raw, assets_map)


def delete_item(student_user_id: int, item_id: str) -> bool:
    row, doc = _load_doc(student_user_id, for_update=True)
    if item_id not in doc["items"]:
        return False
    doc["items"].pop(item_id, None)
    _save_doc(student_user_id, row, doc)
    return True


def user_has_asset_access(user: Any, asset_id: int) -> bool:
    """Check if `user` can access `asset_id` via any student_storage_v1:* record."""
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if _actor_is_admin_or_creator(user):
        return True
    rows = SystemSetting.query.filter(SystemSetting.setting_key.like(f"{STORAGE_KEY_PREFIX}%")).all()
    for row in rows:
        try:
            doc = json.loads(row.setting_value) if isinstance(row.setting_value, str) else row.setting_value
        except Exception:
            continue
        if not isinstance(doc, dict):
            continue
        items = doc.get("items") or {}
        has_asset = any(
            isinstance(v, dict) and v.get("kind", "file") == "file" and int(v.get("asset_id") or 0) == int(asset_id)
            for v in items.values()
        )
        if not has_asset:
            continue
        try:
            student_uid = int(row.setting_key.replace(STORAGE_KEY_PREFIX, "", 1))
        except ValueError:
            continue
        if can_access_student_storage(user, student_uid):
            return True
    return False


def list_teacher_students_with_storage(actor: Any, explicit_mode: str | None = None) -> list[dict[str, Any]]:
    norm_mode = None
    if explicit_mode is not None:
        m = str(explicit_mode).strip().lower()
        if m == "test":
            m = QA_MODE_QA
        if m in {QA_MODE_REAL, QA_MODE_QA, QA_MODE_ALL}:
            norm_mode = m
    mode = get_qa_visibility_mode(actor, explicit_mode=norm_mode)

    q = (
        db.session.query(Student, User)
        .join(User, Student.user_id == User.id)
        .filter(
            Student.user_id.isnot(None),
            Student.is_active.is_(True),
            User.is_active.is_(True),
            db.or_(User.custom_status.is_(None), User.custom_status != "__pending_approval__"),
        )
    )
    if not _actor_is_admin_or_creator(actor):
        visible_uids = set(get_student_user_ids_for_tutor(int(actor.id)))
        if not visible_uids:
            return []
        q = q.filter(Student.user_id.in_(visible_uids))

    rows = q.order_by(Student.name.asc(), User.username.asc()).all()
    if not rows:
        return []

    seen_uids: set[int] = set()
    filtered_pairs: list[tuple[Student, User, bool]] = []
    for st, user in rows:
        uid = int(user.id)
        if uid in seen_uids:
            continue
        if not _is_strictly_student_user(user):
            continue
        is_qa = _is_qa_student_account(user, st)
        if mode == QA_MODE_REAL and is_qa:
            continue
        if mode == QA_MODE_QA and not is_qa:
            continue
        seen_uids.add(uid)
        filtered_pairs.append((st, user, is_qa))

    if not filtered_pairs:
        return []

    uids = [int(u.id) for _, u, _ in filtered_pairs]

    # Batch-fetch storage docs & Telegram links in 2 queries (zero N+1!)
    keys = [_storage_setting_key(uid) for uid in uids]
    settings_map: dict[int, dict[str, Any]] = {}
    for srow in SystemSetting.query.filter(SystemSetting.setting_key.in_(keys)).all():
        try:
            uid = int(srow.setting_key.replace(STORAGE_KEY_PREFIX, "", 1))
            parsed = json.loads(srow.setting_value) if isinstance(srow.setting_value, str) else srow.setting_value
            if isinstance(parsed, dict):
                settings_map[uid] = parsed
        except Exception:
            continue

    # Collect active asset IDs across all fetched storage docs so counts match /storage 1-to-1
    all_asset_ids: set[int] = set()
    for doc in settings_map.values():
        for raw in (doc.get("items") or {}).values():
            if isinstance(raw, dict) and raw.get("kind", "file") == "file" and raw.get("asset_id") is not None:
                try:
                    all_asset_ids.add(int(raw["asset_id"]))
                except (TypeError, ValueError):
                    pass
    active_asset_ids: set[int] = set()
    if all_asset_ids:
        for (aid,) in (
            db.session.query(MaterialAsset.asset_id)
            .filter(MaterialAsset.asset_id.in_(all_asset_ids), MaterialAsset.is_active.is_(True))
            .all()
        ):
            active_asset_ids.add(int(aid))

    tg_profile_uids: set[int] = {
        int(uid)
        for (uid,) in (
            db.session.query(UserProfile.user_id)
            .filter(UserProfile.user_id.in_(uids), UserProfile.telegram_chat_id.isnot(None))
            .all()
        )
    }

    out = []
    for st, user, is_qa in filtered_pairs:
        uid = int(user.id)
        doc = settings_map.get(uid) or _default_storage_doc()
        raw_items = doc.get("items") or {}
        files_count = 0
        notes_count = 0
        last_activity_at = ""
        for raw in raw_items.values():
            if not isinstance(raw, dict):
                continue
            kind = str(raw.get("kind") or "file")
            if kind == "note":
                notes_count += 1
            else:
                try:
                    aid_int = int(raw.get("asset_id") or 0)
                except (TypeError, ValueError):
                    continue
                if aid_int not in active_asset_ids:
                    continue
                files_count += 1
            ts = str(raw.get("updated_at") or raw.get("added_at") or "")
            if ts > last_activity_at:
                last_activity_at = ts

        folders_raw = doc.get("folders") or []
        folders_count = sum(
            1
            for f in folders_raw
            if isinstance(f, dict)
            and str(f.get("id") or "")
            and not (str(f.get("name") or "").strip().lower() == "от преподавателя" or str(f.get("id") or "") == "fld_teacher")
        )
        full_name = str(st.name or getattr(user, "full_name", None) or user.username or f"Ученик #{st.student_id}").strip()
        tg_linked = bool(getattr(user, "telegram_chat_id", None) or getattr(user, "telegram_id", None) or uid in tg_profile_uids)
        out.append({
            "student_id": int(st.student_id),
            "student_user_id": uid,
            "user_id": uid,
            "full_name": full_name,
            "name": full_name,
            "username": str(user.username or ""),
            "initials": _initials_for(full_name),
            "avatar_color": _avatar_color_for(uid),
            "files_count": files_count,
            "notes_count": notes_count,
            "items_count": files_count + notes_count,
            "folders_count": folders_count,
            "last_activity_at": last_activity_at,
            "is_qa": is_qa,
            "tg_linked": tg_linked,
        })

    # Real students always first; then students with files; then alphabetical.
    out.sort(key=lambda x: (1 if x["is_qa"] else 0, -x["items_count"], x["full_name"].lower()))
    return out
