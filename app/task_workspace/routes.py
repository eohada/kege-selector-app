from __future__ import annotations

import logging
import time
import base64
import uuid
import re

logger = logging.getLogger(__name__)

from flask import Blueprint, abort, current_app, jsonify, redirect, render_template, request, session, url_for
from flask_login import login_required

from app.models import db
from core.db_models import User, Lesson, LessonTask, Submission, SubmissionAiReview, AssignmentTask, Answer, StudentWorkspaceFile, TaskCanvasDrawing

from app.assignments.routes import _collect_sandbox_files
from app.limiter import limiter
from app.sandbox.python_runner import (
    normalize_leading_tabs_to_spaces,
    run_python_sandbox,
    run_python_sandbox_detailed,
)
_DEFAULT_RUN_PYTHON_SANDBOX = run_python_sandbox
from app.workspace.routes import (
    _ascii_storage_name,
    _ext as _workspace_ext,
    _is_text_previewable as _workspace_is_text_previewable,
    _read_file_bytes,
    _write_workspace_bytes,
    MAX_FILES_PER_TASK as _MAX_WS_FILES,
    MAX_SANDBOX_FILES as _MAX_SANDBOX_FILES,
    MAX_SANDBOX_TOTAL_BYTES as _MAX_SANDBOX_TOTAL_BYTES,
    MAX_WORKSPACE_FILE_SIZE as _MAX_WS_FILE_SIZE,
    sanitize_workspace_filename,
)
from app.utils.login_session import parse_login_session_user_id

from .error_hints import explain_python_error
from .service import (
    resolve_workspace_context,
    save_workspace_code,
    load_workspace_versions_payload,
    load_workspace_state_payload,
    restore_workspace_version,
    load_workspace_notes,
    save_workspace_version,
    cache_workspace_snapshot,
)
from .socket import emit_workspace_snapshot


task_workspace_bp = Blueprint("task_workspace", __name__, url_prefix="/task-workspace")


def _workspace_actor() -> User:
    """Resolve a fresh actor instead of relying on an expired login instance."""
    try:
        actor_id = parse_login_session_user_id(session.get("_user_id"))
        if actor_id is None:
            raise ValueError("Invalid login session user ID")
    except (TypeError, ValueError):
        abort(401)
    actor = db.session.get(User, actor_id)
    if not actor or not actor.is_active:
        abort(401)
    return actor


@task_workspace_bp.route("/")
@login_required
def workspace_page():
    context_type = (request.args.get("context_type") or "").strip()
    if not context_type:
        abort(400, "Workspace открывается из задания или урока.")
    context_id = request.args.get("context_id", type=int)
    assignment_task_id = request.args.get("assignment_task_id", type=int)
    actor = _workspace_actor()
    ctx = resolve_workspace_context(actor, context_type, context_id, assignment_task_id)
    if context_type == "submission_task" and actor.is_student() and ctx.submission_id:
        from core.db_models import Submission
        sub = db.session.get(Submission, ctx.submission_id)
        if sub and sub.assignment and sub.assignment.hide_before_start and sub.status == "ASSIGNED" and not sub.started_at:
            return redirect(url_for("assignments.submission_view", submission_id=sub.submission_id))
    payload = ctx.as_payload()
    if context_type == "submission_task" and ctx.answer_id:
        answer = db.session.get(Answer, ctx.answer_id)
        payload["answer_files"] = [
            {
                "name": str(item.get("original_name") or item.get("filename") or "Файл ответа"),
                "url": url_for(
                    "assignments.serve_answer_file",
                    submission_id=ctx.submission_id,
                    filename=str(item["filename"]),
                ),
            }
            for item in (answer.files if answer and isinstance(answer.files, list) else [])
            if isinstance(item, dict) and str(item.get("filename") or "").strip()
        ]
    if context_type == "submission_task" and actor.is_student() and not ctx.can_edit and ctx.submission_id:
        review = SubmissionAiReview.query.filter_by(submission_id=ctx.submission_id).order_by(
            SubmissionAiReview.revision_no.desc()
        ).first()
        if review and review.provider in {"gigachat", "code_judge"}:
            from app.ai_lab.platform_homework import student_review_payload
            payload["ai_lab_review"] = student_review_payload(review)
    if request.args.get("embedded") == "answer":
        return render_template("task_workspace.html", workspace=payload, embedded_answer=True)
    if context_type == "submission_task":
        is_review_mode = bool(request.args.get("review") == "1" or (ctx.can_review and not ctx.can_edit))
        return render_template(
            "sandbox/trainer.html",
            room_mode=True,
            homework_mode=True,
            review_mode=is_review_mode,
            homework_workspace=payload,
            room_os_workspace=payload.get("workspace_files"),
            room_os_code=payload.get("code") or payload.get("starter_code") or "",
            room_student_notes="",
            classwork_tasks=[],
            tasks_json="[]",
            lesson=None,
            lesson_id=None,
            student=None,
            studio_state={},
            is_studio_teacher=False,
            linked_homework_url=None,
            linked_lesson_id=payload.get("linked_lesson_id"),
        )
    return render_template("task_workspace.html", workspace=payload)


@task_workspace_bp.route("/api/context")
@login_required
def workspace_context_api():
    context_type = (request.args.get("context_type") or "").strip()
    if not context_type:
        abort(400, "Workspace открывается из задания или урока.")
    context_id = request.args.get("context_id", type=int)
    assignment_task_id = request.args.get("assignment_task_id", type=int)
    ctx = resolve_workspace_context(_workspace_actor(), context_type, context_id, assignment_task_id)
    return jsonify({"success": True, "workspace": ctx.as_payload()})


@task_workspace_bp.route("/api/run", methods=["POST"])
@login_required
@limiter.limit("40/minute")
def workspace_run_api():
    data = request.get_json(silent=True) or {}
    actor = _workspace_actor()
    ctx = resolve_workspace_context(
        actor,
        (data.get("context_type") or "").strip(),
        data.get("context_id"),
        data.get("assignment_task_id"),
    )
    code = normalize_leading_tabs_to_spaces(data.get("code") or "")
    if not code.strip():
        return jsonify({"success": False, "error": "Код пустой"}), 400
    input_text = data.get("input")
    if input_text is None:
        input_text = data.get("input_text") or ""
    if not isinstance(input_text, str):
        input_text = str(input_text)

    owner_user_id = int(ctx.student_user_id or actor.id)
    started = time.perf_counter()
    task_files, excluded_files = _collect_sandbox_files(
        task_id=ctx.task_id,
        user_id=owner_user_id,
        context_type=ctx.context_type,
        context_id=ctx.context_id,
        assignment_task_id=ctx.assignment_task_id,
        submission_id=ctx.submission_id,
        include_readonly_meta=True,
        return_diagnostics=True,
    )
    from app.sandbox.turtle_prelude import extract_turtle_payload, prepare_turtle_code
    exec_code, used_turtle_prelude = prepare_turtle_code(code)
    if used_turtle_prelude and len(exec_code.encode("utf-8")) > 24_000:
        exec_code, used_turtle_prelude = code, False

    if run_python_sandbox is not _DEFAULT_RUN_PYTHON_SANDBOX:
        stdout, stderr, turtle_b64 = run_python_sandbox(
            exec_code,
            task_files=[(fname, fbytes) for fname, fbytes, _ro in task_files],
        )
        run_res = {
            "stdout": stdout,
            "stderr": stderr,
            "turtle_b64": turtle_b64,
            "created_files": [],
        }
    else:
        run_res = run_python_sandbox_detailed(exec_code, task_files=task_files, input_text=input_text)
    extracted = extract_turtle_payload(run_res, used_prelude=used_turtle_prelude)
    stdout = extracted["stdout"]
    stderr = extracted["stderr"]
    turtle_b64 = extracted["turtle_b64"]
    turtle_data = extracted["turtle_data"]
    turtle_mime = extracted["turtle_mime"]
    elapsed_ms = int((time.perf_counter() - started) * 1000)

    persisted_created_files = []
    raw_created = extracted["created_files"]
    if raw_created and ctx.can_edit and actor.id == owner_user_id and ctx.task_id:
        import mimetypes
        from app.storage.s3_service import storage as s3_storage
        scope_kind = f"submission_task_{ctx.assignment_task_id}" if ctx.context_type == "submission_task" else "lesson"
        existing_rows = StudentWorkspaceFile.query.filter_by(
            user_id=owner_user_id,
            task_id=ctx.task_id,
            context_type=scope_kind,
            context_id=ctx.context_id,
        ).all()
        existing_by_name = {row.current_filename: row for row in existing_rows}
        current_count = len(existing_rows)

        for item in raw_created:
            raw_name = str(item.get("name") or "").strip()
            encoded_b64 = item.get("content_b64") or ""
            if not raw_name or not encoded_b64:
                continue
            safe_name = sanitize_workspace_filename(raw_name)
            try:
                content_bytes = base64.b64decode(encoded_b64, validate=True)
            except Exception:
                continue
            if len(content_bytes) > _MAX_WS_FILE_SIZE:
                continue

            existing_row = existing_by_name.get(safe_name)
            if existing_row and existing_row.is_from_task:
                continue
            if existing_row is None and current_count >= _MAX_WS_FILES:
                continue
            try:
                storage_key = _write_workspace_bytes(
                    content_bytes, owner_user_id, ctx.task_id, _ascii_storage_name(safe_name),
                )
            except Exception:
                continue
            mime = mimetypes.guess_type(safe_name)[0] or "text/plain"
            if existing_row is not None:
                old_key = existing_row.storage_path
                existing_row.storage_path = storage_key
                existing_row.file_size = len(content_bytes)
                existing_row.mime_type = mime
                ws_row = existing_row
                if old_key and old_key != storage_key:
                    try:
                        s3_storage.delete_file(old_key)
                    except Exception:
                        pass
            else:
                ws_row = StudentWorkspaceFile(
                    user_id=owner_user_id,
                    task_id=ctx.task_id,
                    context_type=scope_kind,
                    context_id=ctx.context_id,
                    original_filename=safe_name,
                    current_filename=safe_name,
                    storage_path=storage_key,
                    file_size=len(content_bytes),
                    mime_type=mime,
                    is_from_task=False,
                )
                db.session.add(ws_row)
                existing_by_name[safe_name] = ws_row
                current_count += 1
            db.session.flush()
            persisted_created_files.append({
                "id": ws_row.id,
                "name": ws_row.current_filename,
                "filename": ws_row.current_filename,
                "file_size": ws_row.file_size,
                "is_text": bool(_workspace_is_text_previewable(ws_row.current_filename, ws_row.mime_type)),
                "download_url": url_for("workspace.download_file", file_id=ws_row.id),
            })
        if persisted_created_files:
            db.session.commit()
    elif raw_created:
        for item in raw_created:
            name = sanitize_workspace_filename(str(item.get("name") or ""))
            persisted_created_files.append({
                "name": name,
                "filename": name,
                "file_size": int(item.get("size") or 0),
                "is_text": bool(_workspace_is_text_previewable(name, None)),
            })

    # Check for interactive secret achievements
    achievement_unlocked = None
    from core.db_models import Student
    student = Student.query.filter_by(user_id=actor.id).first()
    if student:
        from app.utils.achievement_service import process_achievement_event
        if stderr:
            if 'RecursionError' in stderr:
                res = process_achievement_event(student, 'python_error', event_data={'error_type': 'RecursionError'})
                if res.get('unlocked'): achievement_unlocked = res.get('achievement')
            elif 'ZeroDivisionError' in stderr:
                res = process_achievement_event(student, 'python_error', event_data={'error_type': 'ZeroDivisionError'})
                if res.get('unlocked'): achievement_unlocked = res.get('achievement')

            if 'SyntaxError' in stderr:
                session['_had_syntax_error'] = True
        else:
            if session.pop('_had_syntax_error', None):
                res = process_achievement_event(student, 'syntax_recovery')
                if res.get('unlocked'): achievement_unlocked = res.get('achievement')
            if 'import this' in code or (stdout and 'The Zen of Python' in stdout):
                res = process_achievement_event(student, 'zen_python')
                if res.get('unlocked'): achievement_unlocked = res.get('achievement')

    explained = explain_python_error(stderr) if stderr else ""
    if stderr and excluded_files:
        matched_excl = [ef for ef in excluded_files if ef.get("name") and ef["name"] in stderr]
        if matched_excl:
            extra = "; ".join(f"Файл «{ef['name']}» не передан в Python: {ef['reason']}" for ef in matched_excl)
            explained = f"{explained} ({extra})" if explained else extra

    payload = {
        "success": True,
        "stdout": stdout,
        "stderr": stderr,
        "stderr_explained": explained,
        "elapsed_ms": elapsed_ms,
        "status": "error" if stderr else "ok",
        "exit_code": 1 if stderr else 0,
        "created_files": persisted_created_files,
        "available_files": [
            {"name": fname, "size": len(fbytes), "readonly": bool(is_ro)}
            for fname, fbytes, is_ro in task_files
        ],
        "excluded_files": excluded_files,
        "limits": {
            "max_file_bytes": _MAX_WS_FILE_SIZE,
            "max_total_bytes": _MAX_SANDBOX_TOTAL_BYTES,
            "max_files": _MAX_SANDBOX_FILES,
        },
        "achievement_unlocked": achievement_unlocked,
    }
    if turtle_data:
        payload["turtle_data"] = turtle_data
    if turtle_b64:
        payload["turtle_image_b64"] = turtle_b64
        payload["turtle_image_mime"] = turtle_mime or "image/png"
    payload["turtle_png"] = turtle_b64
    payload["turtle_mime"] = turtle_mime
    return jsonify(payload)


@task_workspace_bp.route("/api/save", methods=["POST"])
@login_required
@limiter.limit("80/minute")
def workspace_save_api():
    data = request.get_json(silent=True) or {}
    actor = _workspace_actor()
    ctx = resolve_workspace_context(
        actor,
        (data.get("context_type") or "").strip(),
        data.get("context_id"),
        data.get("assignment_task_id"),
    )
    if not ctx.can_edit:
        return jsonify({"success": False, "error": "Нет прав на сохранение"}), 403
    # The editor sends playback frames only when there is a new trace chunk.
    # An ordinary code autosave must not erase the already persisted history.
    frames = data.get("playback_frames")
    files = data.get("files")
    open_tabs = data.get("open_tabs")
    active_file = data.get("active_file")
    revision = data.get("revision")
    from core.db_models import utc_now
    try:
        new_rev = save_workspace_code(
            ctx,
            data.get("code") or "",
            data.get("answer") if "answer" in data else None,
            frames=frames,
            notes=data.get("notes"),
            files=files,
            open_tabs=open_tabs,
            active_file=active_file,
            revision=revision,
        )
    except ValueError as e:
        curr_state = load_workspace_state_payload(ctx)
        return jsonify({
            "success": False,
            "error": "stale_revision",
            "message": str(e),
            "current_revision": curr_state.get("revision", 1),
            "workspace_state": curr_state,
        }), 409
    versions = load_workspace_versions_payload(ctx)
    try:
        emit_workspace_snapshot(
            current_app.socketio,
            ctx,
            saved_by=actor.id,
            client_id=str(data.get("client_id") or ""),
        )
    except Exception:
        pass
    return jsonify({
        "success": True,
        "saved": "server",
        "versions": versions,
        "revision": new_rev,
        "ack_ts": utc_now().isoformat(),
    })


@task_workspace_bp.route("/api/code", methods=["POST"])
@login_required
@limiter.limit("80/minute")
def workspace_code_api():
    data = request.get_json(silent=True) or {}
    ctx = resolve_workspace_context(
        _workspace_actor(), data.get("context_type", ""), data.get("context_id"), data.get("assignment_task_id")
    )
    if not ctx.can_edit:
        abort(403)
    code = str(data.get("code") or "")
    files = data.get("files")
    open_tabs = data.get("open_tabs")
    active_file = data.get("active_file")
    revision = data.get("revision")
    # Code tasks submit the OS editor itself; other answer types keep their
    # separate value when the editor autosaves.
    is_code_answer = ctx.as_payload().get("answer_spec", {}).get("type") == "code"
    from core.db_models import utc_now
    try:
        new_rev = save_workspace_code(
            ctx,
            code,
            code if is_code_answer else None,
            files=files,
            open_tabs=open_tabs,
            active_file=active_file,
            revision=revision,
        )
    except ValueError as e:
        curr_state = load_workspace_state_payload(ctx)
        match = re.search(r"current\s+(\d+)", str(e))
        current_rev = int(match.group(1)) if match else int(curr_state.get("revision", 1))
        return jsonify({
            "success": False,
            "error": "stale_revision",
            "message": str(e),
            "current_revision": current_rev,
            "revision": current_rev,
            "workspace_state": curr_state,
        }), 409
    return jsonify({
        "success": True,
        "revision": new_rev,
        "ack_ts": utc_now().isoformat(),
    })


@task_workspace_bp.route("/api/versions")
@login_required
def workspace_versions_api():
    context_type = (request.args.get("context_type") or "").strip()
    if not context_type:
        abort(400, "Workspace открывается из задания или урока.")
    context_id = request.args.get("context_id", type=int)
    assignment_task_id = request.args.get("assignment_task_id", type=int)
    ctx = resolve_workspace_context(_workspace_actor(), context_type, context_id, assignment_task_id)
    return jsonify({"success": True, "versions": load_workspace_versions_payload(ctx)})


@task_workspace_bp.route("/api/versions/<int:version_id>/restore", methods=["POST"])
@login_required
@limiter.limit("20/minute")
def workspace_restore_version_api(version_id):
    data = request.get_json(silent=True) or {}
    actor = _workspace_actor()
    ctx = resolve_workspace_context(
        actor,
        (data.get("context_type") or "").strip(),
        data.get("context_id"),
        data.get("assignment_task_id"),
    )
    if not ctx.can_edit:
        return jsonify({"success": False, "error": "Нет прав на восстановление версии"}), 403
    restored = restore_workspace_version(ctx, version_id)
    try:
        emit_workspace_snapshot(current_app.socketio, ctx, saved_by=actor.id)
    except Exception:
        pass
    return jsonify({"success": True, **restored})


@task_workspace_bp.route("/api/state")
@login_required
def workspace_state_api():
    context_type = (request.args.get("context_type") or "").strip()
    if not context_type:
        abort(400, "Workspace открывается из задания или урока.")
    context_id = request.args.get("context_id", type=int)
    assignment_task_id = request.args.get("assignment_task_id", type=int)
    ctx = resolve_workspace_context(_workspace_actor(), context_type, context_id, assignment_task_id)
    return jsonify({"success": True, "state": load_workspace_state_payload(ctx)})


@task_workspace_bp.route("/api/teacher-code", methods=["GET", "POST"])
@login_required
def workspace_teacher_code_api():
    from .service import load_teacher_code_payload, save_teacher_code

    actor = _workspace_actor()
    data = (request.get_json(silent=True) or {}) if request.method == "POST" else request.args
    ctx = resolve_workspace_context(
        actor,
        (data.get("context_type") or "").strip(),
        data.get("context_id"),
        data.get("assignment_task_id"),
    )
    is_teacher_view = bool(getattr(ctx, "can_review", False))
    if request.method == "GET":
        payload = load_teacher_code_payload(ctx, is_teacher_view=is_teacher_view)
        return jsonify({"success": True, **payload})

    if not is_teacher_view:
        return jsonify({"success": False, "error": "Доступ только для преподавателя"}), 403
    if "teacher_code" in data:
        t_code = str(data.get("teacher_code") if data.get("teacher_code") is not None else "")
    else:
        t_code = load_teacher_code_payload(ctx, is_teacher_view=True)["teacher_code"] or ""
    if len(t_code) > 200_000:
        return jsonify({"success": False, "error": "Код превышает лимит 200 КБ"}), 400
    vis = data.get("visible_to_student")
    if vis is None and "teacher_code_visible_to_student" in data:
        vis = data.get("teacher_code_visible_to_student")
    vis_bool = None if vis is None else bool(vis)
    try:
        saved = save_teacher_code(
            ctx,
            author_user_id=actor.id,
            teacher_code=t_code,
            visible_to_student=vis_bool,
        )
        return jsonify({"success": True, **saved})
    except Exception as exc:
        db.session.rollback()
        logger.warning("save_teacher_code failed: %s", exc, exc_info=True)
        return jsonify({"success": False, "error": "Не удалось сохранить исправление"}), 500


@task_workspace_bp.route("/api/annotations", methods=["GET", "POST"])
@login_required
def workspace_annotations_api():
    from .service import add_annotation, load_annotations_payload

    actor = _workspace_actor()
    data = (request.get_json(silent=True) or {}) if request.method == "POST" else request.args
    ctx = resolve_workspace_context(
        actor,
        (data.get("context_type") or "").strip(),
        data.get("context_id"),
        data.get("assignment_task_id"),
    )
    is_teacher_view = bool(getattr(ctx, "can_review", False))
    if request.method == "GET":
        items = load_annotations_payload(ctx, is_teacher_view=is_teacher_view)
        return jsonify({"success": True, "annotations": items, "can_manage": is_teacher_view})

    if not is_teacher_view:
        return jsonify({"success": False, "error": "Доступ только для преподавателя"}), 403
    try:
        ann = add_annotation(
            ctx,
            author_user=actor,
            line=data.get("line"),
            text=data.get("text") or "",
            visibility=data.get("visibility") or "private",
            kind=data.get("kind") or "code",
        )
        all_items = load_annotations_payload(ctx, is_teacher_view=True)
        return jsonify({"success": True, "annotation": ann, "annotations": all_items}), 201
    except ValueError as ve:
        return jsonify({"success": False, "error": str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning("add_annotation failed: %s", exc, exc_info=True)
        return jsonify({"success": False, "error": "Не удалось сохранить пометку"}), 500


@task_workspace_bp.route("/api/annotations/<string:ann_id>", methods=["PATCH", "DELETE"])
@login_required
def workspace_annotation_item_api(ann_id: str):
    from .service import delete_annotation, load_annotations_payload, update_annotation

    actor = _workspace_actor()
    data = (request.get_json(silent=True) or {}) if request.method == "PATCH" else (request.get_json(silent=True) or request.args)
    ctx = resolve_workspace_context(
        actor,
        (data.get("context_type") or "").strip(),
        data.get("context_id"),
        data.get("assignment_task_id"),
    )
    if not getattr(ctx, "can_review", False):
        return jsonify({"success": False, "error": "Доступ только для преподавателя"}), 403

    try:
        if request.method == "DELETE":
            ok = delete_annotation(ctx, ann_id=ann_id)
            if not ok:
                return jsonify({"success": False, "error": "Пометка не найдена"}), 404
            return jsonify({"success": True, "annotations": load_annotations_payload(ctx, is_teacher_view=True)})

        updated = update_annotation(
            ctx,
            ann_id=ann_id,
            text=data.get("text") if "text" in data else None,
            visibility=data.get("visibility") if "visibility" in data else None,
            line=data.get("line") if "line" in data else None,
            update_line=("line" in data),
        )
        if not updated:
            return jsonify({"success": False, "error": "Пометка не найдена"}), 404
        return jsonify({"success": True, "annotation": updated, "annotations": load_annotations_payload(ctx, is_teacher_view=True)})
    except ValueError as ve:
        return jsonify({"success": False, "error": str(ve)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.warning("annotation mutation failed: %s", exc, exc_info=True)
        return jsonify({"success": False, "error": "Ошибка обновления пометки"}), 500


@task_workspace_bp.route("/api/notes", methods=["GET", "POST"])
@login_required
def workspace_notes_api():
    data = request.get_json(silent=True) or {} if request.method == "POST" else request.args
    ctx = resolve_workspace_context(
        _workspace_actor(), data.get("context_type", ""), data.get("context_id"), data.get("assignment_task_id")
    )
    if request.method == "GET":
        return jsonify({"success": True, "notes": load_workspace_notes(ctx)})
    if not ctx.can_edit:
        abort(403)
    notes = str(data.get("notes") or "")
    if len(notes) > 20_000:
        return jsonify({"success": False, "error": "Заметка слишком длинная"}), 400
    state = load_workspace_state_payload(ctx)
    save_workspace_version(ctx, state["code"], state["answer"], source="notes", notes=notes)
    db.session.commit()
    return jsonify({"success": True, "notes": notes})


@task_workspace_bp.route("/api/bridge", methods=["GET", "POST"])
@login_required
def workspace_bridge_api():
    actor = _workspace_actor()
    data = request.get_json(silent=True) or {} if request.method == "POST" else request.args
    ctx = resolve_workspace_context(actor, data.get("context_type", ""), data.get("context_id"), data.get("assignment_task_id"))
    if ctx.context_type != "submission_task":
        abort(400)
    submission = db.session.get(Submission, ctx.submission_id)
    lesson_id = submission.assignment.lesson_id if submission and submission.assignment else None
    lesson = db.session.get(Lesson, lesson_id) if lesson_id else None
    lesson_tasks = []
    if lesson and lesson.student_id == ctx.student_id:
        lesson_tasks = LessonTask.query.filter_by(lesson_id=lesson.lesson_id).order_by(LessonTask.lesson_task_id).all()
    if request.method == "GET":
        return jsonify({
            "success": True,
            "lesson": {"id": lesson.lesson_id, "title": lesson.topic or "Урок", "url": f"/lesson/{lesson.lesson_id}/room"} if lesson else None,
            "lesson_os_code": bool(((lesson.review_summaries or {}).get("_os_workspace") or {}).get("code")) if lesson else False,
            "lesson_tasks": [{"id": item.lesson_task_id, "title": (getattr(item.task, "title", None) or f"Задание {item.task_id}")} for item in lesson_tasks],
            "assignment_tasks": [item for item in ctx.tasks_nav if item["assignment_task_id"] != ctx.assignment_task_id],
        })
    if not ctx.can_edit or actor.id != ctx.student_user_id:
        abort(403)
    if data.get("direction") == "to_lesson":
        if not lesson:
            abort(404)
        current_state = load_workspace_state_payload(ctx)
        note_parts = [current_state["notes"]]
        if data.get("include_code", True) and current_state["code"].strip():
            note_parts.append(f"Код из задания {ctx.task_position}:\n```python\n{current_state['code']}\n```")
        start = f"[Домашняя работа #{ctx.submission_id} · задание {ctx.task_position}]"
        end = "[/Домашняя работа]"
        existing = re.sub(re.escape(start) + r".*?" + re.escape(end), "", lesson.student_notes or "", flags=re.DOTALL).strip()
        block = "\n\n".join(part.strip() for part in note_parts if part.strip())
        merged = (existing + "\n\n" + start + "\n" + block + "\n" + end).strip()
        if len(merged) > 20_000:
            return jsonify({"success": False, "error": "В заметках урока не хватает места для переноса"}), 400
        lesson.student_notes = merged
        db.session.commit()
        return jsonify({"success": True, "message": "Заметки и код сохранены в OS урока"})
    source_type = str(data.get("source_type") or "")
    source_id = data.get("source_id")
    source_ctx = None
    if source_type == "lesson_notes":
        if not lesson:
            abort(404)
        source_notes = lesson.student_notes or ""
        source_state = None
    elif source_type == "lesson_os":
        if not lesson or source_id != lesson.lesson_id:
            abort(403)
        stored_os = (lesson.review_summaries or {}).get("_os_workspace") or {}
        source_state = {"code": stored_os.get("code") or ""}
        source_notes = lesson.student_notes or ""
    elif source_type == "lesson_task":
        if not any(item.lesson_task_id == source_id for item in lesson_tasks):
            abort(403)
        source_ctx = resolve_workspace_context(actor, "lesson_task", source_id)
        source_state = load_workspace_state_payload(source_ctx)
        source_notes = source_state["notes"]
    elif source_type == "assignment_task":
        if not any(item["assignment_task_id"] == source_id for item in ctx.tasks_nav):
            abort(403)
        source_ctx = resolve_workspace_context(actor, "submission_task", ctx.submission_id, source_id)
        source_state = load_workspace_state_payload(source_ctx)
        source_notes = source_state["notes"]
    else:
        abort(400)
    target_state = load_workspace_state_payload(ctx)
    merged_notes = "\n\n".join(part for part in [target_state["notes"].strip(), source_notes.strip()] if part)[:20_000]
    copied_code = source_state["code"] if source_state and data.get("include_code", True) else target_state["code"]
    save_workspace_version(ctx, copied_code, target_state["answer"], source="transfer", notes=merged_notes)
    if source_state and data.get("include_code", True):
        answer_row = Answer.query.filter_by(submission_id=ctx.submission_id, assignment_task_id=ctx.assignment_task_id).first()
        if not answer_row:
            assignment_task = db.session.get(AssignmentTask, ctx.assignment_task_id)
            answer_row = Answer(
                submission_id=ctx.submission_id,
                assignment_task_id=ctx.assignment_task_id,
                max_score=assignment_task.max_score,
            )
            db.session.add(answer_row)
        answer_row.student_code = copied_code
    if source_ctx is not None:
        source_kind = "lesson" if source_type == "lesson_task" else f"submission_task_{source_id}"
        target_kind = f"submission_task_{ctx.assignment_task_id}"
        source_files = StudentWorkspaceFile.query.filter_by(
            user_id=ctx.student_user_id, task_id=source_ctx.task_id,
            context_type=source_kind, context_id=source_ctx.context_id,
        ).all()
        if not source_files and source_type == "assignment_task" and sum(item["task_id"] == source_ctx.task_id for item in ctx.tasks_nav) == 1:
            source_files = StudentWorkspaceFile.query.filter_by(
                user_id=ctx.student_user_id, task_id=source_ctx.task_id,
                context_type="submission", context_id=ctx.submission_id,
            ).all()
        target_files = StudentWorkspaceFile.query.filter_by(
            user_id=ctx.student_user_id, task_id=ctx.task_id,
            context_type=target_kind, context_id=ctx.submission_id,
        ).all()
        if sum(item["task_id"] == ctx.task_id for item in ctx.tasks_nav) == 1:
            target_files += StudentWorkspaceFile.query.filter_by(
                user_id=ctx.student_user_id, task_id=ctx.task_id,
                context_type="submission", context_id=ctx.submission_id,
            ).all()
        names = {item.current_filename for item in target_files}
        for item in source_files:
            file_bytes = _read_file_bytes(item)
            if file_bytes is None:
                db.session.rollback()
                return jsonify({"success": False, "error": f"Не удалось скопировать файл {item.current_filename}"}), 409
            name = item.current_filename
            if name in names:
                stem, dot, ext = name.rpartition(".")
                stem = stem if dot else name
                ext = "." + ext if dot else ""
                name = f"{stem}-копия-{item.id}{ext}"
            names.add(name)
            storage_path = _write_workspace_bytes(file_bytes, ctx.student_user_id, ctx.task_id, f"{uuid.uuid4().hex}_{name}")
            db.session.add(StudentWorkspaceFile(
                user_id=ctx.student_user_id, task_id=ctx.task_id,
                context_type=target_kind, context_id=ctx.submission_id,
                original_filename=item.original_filename, current_filename=name,
                storage_path=storage_path, file_size=len(file_bytes),
                mime_type=item.mime_type, is_from_task=False,
            ))
        drawing = TaskCanvasDrawing.query.filter_by(
            user_id=ctx.student_user_id, task_id=source_ctx.task_id,
            context_type=source_kind, context_id=source_ctx.context_id,
        ).first()
        if drawing and data.get("include_canvas", True):
            target_drawing = TaskCanvasDrawing.query.filter_by(
                user_id=ctx.student_user_id, task_id=ctx.task_id,
                context_type=target_kind, context_id=ctx.submission_id,
            ).first()
            if not target_drawing:
                target_drawing = TaskCanvasDrawing(
                    user_id=ctx.student_user_id, task_id=ctx.task_id,
                    context_type=target_kind, context_id=ctx.submission_id,
                )
                db.session.add(target_drawing)
            target_drawing.strokes_json = drawing.strokes_json
            target_drawing.thumbnail_url = drawing.thumbnail_url
    db.session.commit()
    cache_workspace_snapshot(ctx, copied_code, target_state["answer"], source="transfer")
    return jsonify({"success": True, "message": "Материалы скопированы в пространство задания"})
