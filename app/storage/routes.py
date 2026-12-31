"""
Upload routes for S3/local storage.
Supports both JSON API responses and HTMX HTML fragments.
"""
from __future__ import annotations

import os
import json
import logging

from flask import Blueprint, request, jsonify, render_template_string, send_file, abort, make_response
from flask_login import login_required, current_user

from app.storage.s3_service import storage

logger = logging.getLogger(__name__)

storage_bp = Blueprint('storage', __name__, url_prefix='/storage')

ALLOWED_EXTENSIONS = {
    'jpg', 'jpeg', 'png', 'gif', 'webp', 'svg',
    'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx',
    'txt', 'csv', 'zip', 'rar', 'mp3', 'mp4',
}

MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 MB


def _allowed_file(filename: str) -> bool:
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


HTMX_FILE_ITEM = """
<div class="flex items-center gap-2 p-2 bg-bg-app rounded-btn text-sm"
     data-file-key="{{ key }}">
  <span class="truncate flex-1">{{ name }}</span>
  <a href="{{ url }}" target="_blank"
     class="text-accent hover:underline text-xs">открыть</a>
  <input type="hidden" name="file_keys[]" value="{{ key }}">
</div>
"""


@storage_bp.route('/upload', methods=['POST'])
@login_required
def upload_file():
    """
    Accept multipart file upload.
    Returns JSON or HTMX HTML fragment based on HX-Request header.
    """
    if 'file' not in request.files:
        return _error_response('Файл не найден в запросе', 400)

    uploaded = request.files.getlist('file')
    if not uploaded or not uploaded[0].filename:
        return _error_response('Файл не выбран', 400)

    folder = request.form.get('folder', 'uploads')
    results = []

    for f in uploaded:
        if not f.filename:
            continue

        if not _allowed_file(f.filename):
            return _error_response(
                f'Недопустимый формат файла: {f.filename}', 400,
            )

        f.stream.seek(0, 2)
        size = f.stream.tell()
        f.stream.seek(0)

        if size > MAX_FILE_SIZE:
            return _error_response(
                f'Файл слишком большой: {f.filename} ({size // 1024 // 1024} МБ)', 400,
            )

        try:
            key = storage.upload_file(f, folder=folder)
            url = storage.get_url(key)
            results.append({
                'key': key,
                'name': f.filename,
                'url': url,
                'size': size,
            })
        except Exception as e:
            logger.error(f"Upload failed for {f.filename}: {e}", exc_info=True)
            return _error_response(f'Ошибка загрузки: {f.filename}', 500)

    is_htmx = request.headers.get('HX-Request') == 'true'

    if is_htmx:
        html_parts = []
        for r in results:
            html_parts.append(render_template_string(
                HTMX_FILE_ITEM,
                key=r['key'],
                name=r['name'],
                url=r['url'],
            ))
        return '\n'.join(html_parts), 200

    return jsonify({'success': True, 'files': results}), 200


def _can_access_google_drive_file(user, safe_fid: str) -> bool:
    """ACL check for /storage/google-drive/<file_id>: fail closed unless authorized."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    role = str(getattr(user, 'role', '') or '').strip().lower()
    if (
        role in ('creator', 'admin', 'chief_admin')
        or getattr(user, 'is_creator', lambda: False)()
        or getattr(user, 'is_admin', lambda: False)()
        or getattr(user, 'is_chief_admin', lambda: False)()
    ):
        return True

    from core.db_models import (
        FamilyTie,
        Lesson,
        LibraryMaterial,
        Student,
        Submission,
        Tasks,
        TheoryBlock,
    )
    from sqlalchemy import or_, cast, String

    pattern = f'%{safe_fid}%'
    # 1. Shared educational task bank / theory assets
    if Tasks.query.filter(
        or_(
            Tasks.content_html.ilike(pattern),
            cast(Tasks.attached_files, String).ilike(pattern),
        )
    ).first() is not None:
        return True
    if TheoryBlock.query.filter(
        or_(
            TheoryBlock.content.ilike(pattern),
            cast(TheoryBlock.pdf_path, String).ilike(pattern),
        )
    ).first() is not None:
        return True

    uid = int(user.id)
    # 2. LibraryMaterial ownership / teacher-student visibility
    mats = LibraryMaterial.query.filter(
        or_(
            cast(LibraryMaterial.file_path, String).ilike(pattern),
            cast(LibraryMaterial.filename, String).ilike(pattern),
        )
    ).all()
    if mats:
        from app.realtime.events import _resolve_teacher_student_user_ids
        for mat in mats:
            if mat.teacher_id and int(mat.teacher_id) == uid:
                return True
            if mat.is_visible_to_students and mat.teacher_id:
                allowed_uids = _resolve_teacher_student_user_ids(mat.teacher_id)
                if uid in allowed_uids:
                    return True
                if role == 'parent':
                    child_uids = {
                        int(t.student_id)
                        for t in FamilyTie.query.filter_by(parent_id=uid, is_confirmed=True).all()
                        if t.student_id
                    }
                    if child_uids & allowed_uids:
                        return True

    # 3. Lesson materials attached to accessible lessons
    lessons = Lesson.query.filter(
        or_(
            cast(Lesson.materials, String).ilike(pattern),
            cast(Lesson.content, String).ilike(pattern),
            cast(Lesson.homework, String).ilike(pattern),
        )
    ).all()
    if lessons:
        from app.utils.relationship_scope import can_user_access_student
        for lesson in lessons:
            st = lesson.student
            if st is None:
                continue
            if getattr(st, 'user_id', None) and int(st.user_id) == uid:
                return True
            if getattr(st, 'mentor_id', None) and int(st.mentor_id) == uid:
                return True
            if can_user_access_student(user, student_user_id=getattr(st, 'user_id', None), student_platform_id=getattr(st, 'platform_id', None)):
                return True
            if role == 'parent' and getattr(st, 'user_id', None):
                if FamilyTie.query.filter_by(parent_id=uid, student_id=int(st.user_id), is_confirmed=True).first():
                    return True

    return False


@storage_bp.route('/google-drive/<file_id>', methods=['GET'])
@login_required
def serve_google_drive_file(file_id):
    """Serve private Drive assets through the authenticated BooStudy session with disk caching."""
    if not file_id or len(file_id) > 200:
        abort(404)

    safe_fid = "".join(c for c in file_id if c.isalnum() or c in ('_', '-'))
    if not safe_fid:
        abort(404)

    if not _can_access_google_drive_file(current_user, safe_fid):
        abort(403)

    cache_dir = os.path.join(storage.local_upload_dir or 'uploads', 'gdrive_cache')
    os.makedirs(cache_dir, exist_ok=True)
    cached_file = os.path.join(cache_dir, f"{safe_fid}.bin")
    cached_meta = os.path.join(cache_dir, f"{safe_fid}.json")

    # Serve from cache if already downloaded
    if os.path.isfile(cached_file) and os.path.isfile(cached_meta):
        try:
            with open(cached_meta, 'r', encoding='utf-8') as mf:
                meta = json.load(mf)
            response = send_file(
                cached_file,
                mimetype=meta.get('mime_type') or 'image/png',
                as_attachment=False,
                download_name=meta.get('filename') or f"{safe_fid}.png",
                conditional=True,
                max_age=86400 * 30,
            )
            response.headers['Cache-Control'] = 'private, max-age=2592000, immutable'
            return response
        except Exception:
            pass

    if not storage.use_google_drive:
        resp = make_response("Asset not found in local cache and remote Drive disabled", 404)
        resp.headers['Cache-Control'] = 'private, no-cache'
        return resp

    # Release the SQLAlchemy connection BEFORE blocking on remote Google Drive HTTP I/O
    # so slow image fetches can never exhaust QueuePool under concurrent room loads.
    try:
        from app.models import db
        db.session.remove()
    except Exception:
        pass

    # Thread-safe download & cache write
    try:
        file_obj, mime_type, filename = storage.download_google_drive_file(file_id)
        data = file_obj.getvalue()
        temp_file = cached_file + '.tmp'
        with open(temp_file, 'wb') as f:
            f.write(data)
        os.replace(temp_file, cached_file)

        with open(cached_meta, 'w', encoding='utf-8') as mf:
            json.dump({'mime_type': mime_type, 'filename': filename}, mf)
    except Exception as exc:
        logger.error('Google Drive asset read failed for %s: %s', file_id, exc, exc_info=True)
        resp = make_response("Asset not found", 404)
        resp.headers['Cache-Control'] = 'private, no-cache'
        return resp

    response = send_file(
        cached_file,
        mimetype=mime_type,
        as_attachment=False,
        download_name=filename,
        conditional=True,
        max_age=86400 * 30,
    )
    response.headers['Cache-Control'] = 'private, max-age=2592000, immutable'
    return response


def _error_response(message: str, status: int):
    is_htmx = request.headers.get('HX-Request') == 'true'
    if is_htmx:
        return (
            f'<div class="text-red-500 text-sm p-2">{message}</div>',
            status,
        )
    return jsonify({'success': False, 'error': message}), status


# ======================================================================
# STUDENT MINI-STORAGE ROUTES & API (v3.23.0, zero DB migrations)
# ======================================================================
def _resolve_target_student_uid(raw_id=None) -> int:
    from app.storage.service import can_access_student_storage
    sid = raw_id
    if sid is None:
        sid = request.args.get('student_user_id') or (request.form.get('student_user_id') if request.form else None)
    if sid is None:
        payload = request.get_json(silent=True) or {}
        sid = payload.get('student_user_id')
    if sid is None or str(sid).strip() == '':
        return int(current_user.id)
    try:
        sid_int = int(sid)
    except (TypeError, ValueError):
        abort(400, description='Некорректный student_user_id')
    if not can_access_student_storage(current_user, sid_int):
        abort(403, description='Нет доступа к этому хранилищу')
    return sid_int


@storage_bp.route('', methods=['GET'])
@storage_bp.route('/', methods=['GET'])
@login_required
def student_storage_page():
    from flask import render_template, redirect
    from app.storage.service import _actor_is_teacher, get_storage_state

    req_sid = request.args.get('student_user_id', type=int)
    if req_sid is None and _actor_is_teacher(current_user) and not current_user.is_student():
        return redirect('/library?tab=students')
    target_uid = _resolve_target_student_uid(req_sid)
    state = get_storage_state(target_uid)
    return render_template(
        'sandbox/student_storage.html',
        storage_student_user_id=target_uid,
        storage_student_name=state.get('student_name') or current_user.username,
        is_teacher_view=int(current_user.id) != int(target_uid),
    )


@storage_bp.route('/api/state', methods=['GET'])
@login_required
def storage_api_state():
    from app.storage.service import get_storage_state
    target_uid = _resolve_target_student_uid()
    return jsonify({'success': True, **get_storage_state(target_uid)})


@storage_bp.route('/api/folders', methods=['POST'])
@login_required
def storage_api_create_folder():
    from app.models import db
    from app.storage.service import create_folder, get_storage_state
    data = request.get_json(silent=True) or {}
    target_uid = _resolve_target_student_uid(data.get('student_user_id'))
    try:
        folder = create_folder(
            target_uid,
            name=data.get('name') or '',
            color=data.get('color') or 'indigo',
            icon=data.get('icon') or 'ph-folder',
        )
        return jsonify({'success': True, 'folder': folder, 'state': get_storage_state(target_uid)}), 201
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('create_folder failed: %s', exc)
        return jsonify({'success': False, 'error': 'Не удалось создать папку'}), 500


@storage_bp.route('/api/folders/<string:folder_id>', methods=['PATCH', 'DELETE'])
@login_required
def storage_api_folder_item(folder_id: str):
    from app.models import db
    from app.storage.service import delete_folder, get_storage_state, update_folder
    data = request.get_json(silent=True) or {}
    target_uid = _resolve_target_student_uid(data.get('student_user_id'))
    try:
        if request.method == 'DELETE':
            ok = delete_folder(target_uid, folder_id)
            if not ok:
                return jsonify({'success': False, 'error': 'Папка не найдена'}), 404
            return jsonify({'success': True, 'state': get_storage_state(target_uid)})
        updated = update_folder(
            target_uid,
            folder_id,
            name=data.get('name') if 'name' in data else None,
            color=data.get('color') if 'color' in data else None,
        )
        if not updated:
            return jsonify({'success': False, 'error': 'Папка не найдена'}), 404
        return jsonify({'success': True, 'folder': updated, 'state': get_storage_state(target_uid)})
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('folder mutation failed: %s', exc)
        return jsonify({'success': False, 'error': 'Ошибка обновления папки'}), 500


@storage_bp.route('/api/upload', methods=['POST'])
@login_required
def storage_api_upload():
    from app.models import db
    from app.storage.service import get_storage_state, upload_to_student_storage
    target_uid = _resolve_target_student_uid(request.form.get('student_user_id'))
    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({'success': False, 'error': 'Файл не выбран'}), 400
    folder_id = (request.form.get('folder_id') or '').strip()
    display_name = (request.form.get('display_name') or '').strip()
    note = (request.form.get('note') or '').strip()
    notify_raw = str(request.form.get('notify_telegram') or '1').strip().lower()
    notify_tg = notify_raw not in {'0', 'false', 'off', 'no'}
    try:
        item = upload_to_student_storage(
            actor=current_user,
            student_user_id=target_uid,
            file_obj=f,
            folder_id=folder_id,
            display_name=display_name,
            note=note,
            notify_telegram=notify_tg,
        )
        try:
            from app.realtime.events import emit_file_event
            emit_file_event(
                'file.shared_to_student',
                file_id=int(item.get('asset_id') or 0) or None,
                title=str(item.get('display_name') or item.get('file_name') or 'Файл'),
                category='student_storage',
                teacher_id=current_user.id,
                target_student_user_id=int(target_uid),
                actor_id=current_user.id,
                extra_payload={'item_id': item.get('id'), 'folder_id': folder_id},
                defer_to_commit=False,
            )
        except Exception:
            pass
        return jsonify({'success': True, 'item': item, 'state': get_storage_state(target_uid)}), 201
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('storage_api_upload failed: %s', exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Не удалось загрузить файл'}), 500


@storage_bp.route('/api/notes', methods=['POST'])
@login_required
def storage_api_create_note():
    from app.models import db
    from app.storage.service import create_note, get_storage_state
    data = request.get_json(silent=True) or {}
    target_uid = _resolve_target_student_uid(data.get('student_user_id'))
    try:
        item = create_note(
            target_uid,
            actor=current_user,
            title=data.get('title') or '',
            content=data.get('content') or '',
            folder_id=data.get('folder_id') or '',
        )
        return jsonify({'success': True, 'item': item, 'state': get_storage_state(target_uid)}), 201
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('create_note failed: %s', exc)
        return jsonify({'success': False, 'error': 'Не удалось сохранить заметку'}), 500


@storage_bp.route('/api/notes/<string:note_id>', methods=['PATCH', 'DELETE'])
@login_required
def storage_api_note_item(note_id: str):
    from app.models import db
    from app.storage.service import delete_item, get_storage_state, update_note
    data = request.get_json(silent=True) or {}
    target_uid = _resolve_target_student_uid(data.get('student_user_id'))
    try:
        if request.method == 'DELETE':
            if not delete_item(target_uid, note_id):
                return jsonify({'success': False, 'error': 'Заметка не найдена'}), 404
            return jsonify({'success': True, 'state': get_storage_state(target_uid)})
        updated = update_note(
            target_uid,
            note_id,
            title=data.get('title') if 'title' in data else None,
            content=data.get('content') if 'content' in data else None,
            folder_id=data.get('folder_id') if 'folder_id' in data else None,
            pinned=data.get('pinned') if 'pinned' in data else None,
        )
        if not updated:
            return jsonify({'success': False, 'error': 'Заметка не найдена'}), 404
        return jsonify({'success': True, 'item': updated, 'state': get_storage_state(target_uid)})
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('note mutation failed: %s', exc)
        return jsonify({'success': False, 'error': 'Ошибка обновления заметки'}), 500


@storage_bp.route('/api/items/<string:item_id>', methods=['PATCH', 'DELETE'])
@login_required
def storage_api_item_mutate(item_id: str):
    from app.models import db
    from app.storage.service import delete_item, get_storage_state, update_item
    data = request.get_json(silent=True) or {}
    target_uid = _resolve_target_student_uid(data.get('student_user_id'))
    try:
        if request.method == 'DELETE':
            if not delete_item(target_uid, item_id):
                return jsonify({'success': False, 'error': 'Элемент не найден'}), 404
            try:
                from app.realtime.events import emit_file_event
                emit_file_event(
                    'file.deleted',
                    title='Файл удалён',
                    category='student_storage',
                    teacher_id=current_user.id,
                    target_student_user_id=int(target_uid),
                    actor_id=current_user.id,
                    extra_payload={'item_id': item_id},
                    defer_to_commit=False,
                )
            except Exception:
                pass
            return jsonify({'success': True, 'state': get_storage_state(target_uid)})
        updated = update_item(
            target_uid,
            item_id,
            display_name=data.get('display_name') if 'display_name' in data else None,
            folder_id=data.get('folder_id') if 'folder_id' in data else None,
            note=data.get('note') if 'note' in data else None,
            pinned=data.get('pinned') if 'pinned' in data else None,
        )
        if not updated:
            return jsonify({'success': False, 'error': 'Элемент не найден'}), 404
        return jsonify({'success': True, 'item': updated, 'state': get_storage_state(target_uid)})
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('item mutation failed: %s', exc)
        return jsonify({'success': False, 'error': 'Ошибка обновления элемента'}), 500


@storage_bp.route('/api/file/<int:asset_id>/text-preview', methods=['GET'])
@login_required
def storage_api_text_preview(asset_id: int):
    from flask import current_app
    from app.models import LessonMaterialLink, MaterialAsset, db
    from app.storage.service import MAX_TEXT_PREVIEW_BYTES, TEXT_PREVIEW_EXTS, user_has_asset_access
    from app.uploads.routes import _can_access_lesson

    asset = db.session.get(MaterialAsset, int(asset_id))
    if not asset or not asset.is_active:
        return jsonify({'success': False, 'error': 'Файл не найден'}), 404
    has_access = asset.owner_user_id == current_user.id or user_has_asset_access(current_user, asset.asset_id)
    if not has_access:
        for link in LessonMaterialLink.query.filter_by(asset_id=asset.asset_id).all():
            if link.lesson and _can_access_lesson(link.lesson):
                has_access = True
                break
    if not has_access:
        return jsonify({'success': False, 'error': 'Нет доступа'}), 403
    ext = os.path.splitext(asset.file_name or '')[1].lower().lstrip('.')
    if ext not in TEXT_PREVIEW_EXTS:
        return jsonify({'success': False, 'error': 'Формат не поддерживается для текстового предпросмотра'}), 400
    if not asset.storage_path:
        return jsonify({'success': False, 'error': 'Файл отсутствует на диске'}), 404
    abs_path = os.path.join(current_app.root_path, asset.storage_path)
    if not os.path.isfile(abs_path):
        return jsonify({'success': False, 'error': 'Файл не найден на диске'}), 404
    with open(abs_path, 'rb') as fp:
        raw = fp.read(MAX_TEXT_PREVIEW_BYTES + 1)
    truncated = len(raw) > MAX_TEXT_PREVIEW_BYTES
    text = raw[:MAX_TEXT_PREVIEW_BYTES].decode('utf-8', errors='replace')
    return jsonify({
        'success': True,
        'asset_id': asset.asset_id,
        'file_name': asset.file_name,
        'ext': ext,
        'content': text,
        'truncated': truncated,
    })


@storage_bp.route('/api/teacher/students', methods=['GET'])
@login_required
def storage_api_teacher_students():
    from app.storage.service import _actor_is_teacher, list_teacher_students_with_storage
    from app.utils.qa_visibility import get_qa_visibility_mode
    if not _actor_is_teacher(current_user):
        return jsonify({'success': False, 'error': 'Доступ только для преподавателя'}), 403
    explicit_mode = request.args.get('mode')
    if explicit_mode is not None:
        explicit_mode = str(explicit_mode).strip().lower() or None
        if explicit_mode == 'test':
            explicit_mode = 'qa'
    mode = get_qa_visibility_mode(current_user, explicit_mode=explicit_mode)
    return jsonify({
        'success': True,
        'qa_mode': mode,
        'students': list_teacher_students_with_storage(current_user, explicit_mode=explicit_mode),
    })


@storage_bp.route('/api/share', methods=['POST'])
@login_required
def storage_api_share():
    from app.models import db
    from app.storage.service import _actor_is_teacher, share_asset_to_students
    if not _actor_is_teacher(current_user):
        return jsonify({'success': False, 'error': 'Доступ только для преподавателя'}), 403
    data = request.get_json(silent=True) or {}
    asset_id = data.get('asset_id')
    student_user_ids = data.get('student_user_ids') or []
    if not asset_id or not isinstance(student_user_ids, list) or not student_user_ids:
        return jsonify({'success': False, 'error': 'Выберите файл и хотя бы одного ученика'}), 400
    try:
        res = share_asset_to_students(
            actor=current_user,
            asset_id=int(asset_id),
            student_user_ids=student_user_ids,
            folder_id=str(data.get('folder_id') or ''),
            note=str(data.get('note') or ''),
            notify_telegram=bool(data.get('notify_telegram', True)),
        )
        try:
            from app.models import MaterialAsset
            from app.realtime.events import emit_file_event
            asset = db.session.get(MaterialAsset, int(asset_id))
            title = getattr(asset, 'title', None) or getattr(asset, 'file_name', None) or 'Файл'
            for suid in student_user_ids:
                try:
                    emit_file_event(
                        'file.shared_to_student',
                        file_id=int(asset_id),
                        title=str(title),
                        category='student_storage',
                        teacher_id=current_user.id,
                        target_student_user_id=int(suid),
                        actor_id=current_user.id,
                        extra_payload={'folder_id': str(data.get('folder_id') or '')},
                        defer_to_commit=False,
                    )
                except Exception:
                    pass
        except Exception:
            pass
        return jsonify({'success': True, **res})
    except PermissionError as pe:
        return jsonify({'success': False, 'error': str(pe)}), 403
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning('storage_api_share failed: %s', exc)
        return jsonify({'success': False, 'error': 'Не удалось отправить файл'}), 500
