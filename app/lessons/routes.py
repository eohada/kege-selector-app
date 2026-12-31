from app.services.daily_service import DailyService
from app.services.livekit_service import LiveKitService
"""
Маршруты для управления уроками
"""
import logging
import os
import json
import re
import uuid
import base64
import binascii
import mimetypes
import math
import textwrap
from io import BytesIO
from html import escape as html_escape, unescape as html_unescape
from datetime import timezone as dt_timezone
from urllib.parse import urlparse
from werkzeug.utils import secure_filename
from app.uploads.service import save_uploaded_file
from flask import abort
from flask import render_template, request, redirect, url_for, flash, jsonify, make_response, current_app, send_from_directory, send_file  # current_app нужен для определения типа БД (Postgres)
from flask_login import login_required, current_user  # comment
from sqlalchemy import text, or_  # text нужен для setval(pg_get_serial_sequence(...)) при сбитых sequences
from sqlalchemy.exc import OperationalError, ProgrammingError
from app.utils.db_migrations import ensure_schema_columns
from app.auth.rbac_utils import check_access, get_user_scope, has_permission
from app import csrf

from app.lessons import lessons_bp
from app.lessons.lifecycle import (
    LessonLifecycleError,
    deduct_lesson_balance,
    record_lesson_event,
    record_lesson_outcome_saved,
    record_lesson_timer_elapsed,
    sync_learning_item_status,
    transition_lesson_status,
)
from app.lessons.forms import LessonForm, ensure_introductory_without_homework
from app.lessons.utils import get_sorted_assignments, perform_auto_check, normalize_answer_value  # comment
from app.models import Lesson, LessonTask, LessonTaskAttempt, LessonMessage, Student, Tasks, TaskSolution, LessonTaskTeacherComment, User, GradebookEntry, Assignment, AssignmentTask, Submission, Answer, LessonParticipantBan, LessonWhiteboard, LessonWhiteboardOperation, MiroUserToken, Course, TheoryBlock, StudentTheoryAccess, LessonOutcome, LearningItem, db, moscow_now, MOSCOW_TZ, TOMSK_TZ
from sqlalchemy.orm.attributes import flag_modified
from core.audit_logger import audit_logger
from app.notifications.service import notify_student_and_parents, enqueue_assignment_notification
from app.models import FamilyTie  # для доступа родителя к диалогам
from app.utils.relationship_scope import can_user_access_student
from app.utils.course_tasks import get_task_numbers
from app.utils.datetime_utc import effective_timezone_name
from app.utils.lesson_time import parse_local_lesson_datetime, lesson_storage_to_local
from app.utils.jinja_filters import prepare_task_content_html, sanitize_html
from app.lessons.whiteboard_service import (
    WhiteboardConflict,
    WhiteboardOperationError,
    board_payload,
    can_student_edit_page,
    boostudy_export,
    excalidraw_export,
    get_or_create_board,
    import_boostudy_payload,
    import_excalidraw_payload,
    normalize_import_pages,
    persist_operations,
)

logger = logging.getLogger(__name__)


def _task_display_title(task, fallback: str) -> str:
    """Возвращает совместимое название задания, включая ручные задания без поля title."""
    explicit_title = getattr(task, 'title', None) if task is not None else None
    if explicit_title:
        return str(explicit_title).strip()[:180]

    content_html = str(getattr(task, 'content_html', '') or '') if task is not None else ''
    match = re.search(
        r'<h4\b[^>]*class=["\'][^"\']*\btask-title\b[^"\']*["\'][^>]*>(.*?)</h4>',
        content_html,
        re.IGNORECASE | re.DOTALL,
    )
    if match:
        title = re.sub(r'<[^>]+>', ' ', match.group(1))
        title = ' '.join(html_unescape(title).split())
        if title:
            return title[:180]
    return fallback


def _task_room_description(task) -> str:
    """Убирает служебный заголовок ручного задания из тела и нормализует пути к ассетам/картинкам."""
    content_html = str(getattr(task, 'content_html', '') or '') if task is not None else ''
    clean_html = re.sub(
        r'^\s*<h4\b[^>]*class=["\'][^"\']*\btask-title\b[^"\']*["\'][^>]*>.*?</h4>\s*',
        '',
        content_html,
        count=1,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not clean_html or not task:
        return clean_html
    try:
        from app.utils.jinja_filters import normalize_task_content_assets, prepare_task_content_html
        return normalize_task_content_assets(
            prepare_task_content_html(clean_html),
            getattr(task, 'attached_files', None),
            getattr(task, 'source_url', None),
        )
    except Exception:
        return clean_html


def _lesson_room_task_payload(lesson_task: LessonTask) -> dict:
    """Сериализует задание для комнаты, включая состояние показа ученику."""
    task = lesson_task.task
    fallback_title = f'Задание №{task.task_number}' if task and task.task_number else 'Задание'
    lesson = Lesson.query.get(lesson_task.lesson_id)
    assignment_type = (lesson_task.assignment_type or 'homework').strip().lower()
    attempts_used = len(lesson_task.attempts or [])
    try:
        max_attempts = max(1, int(lesson_task.get_effective_max_attempts()))
    except (TypeError, ValueError):
        max_attempts = 1
    can_submit = bool(
        lesson
        and _is_task_submit_enabled(lesson, assignment_type)
        and (lesson_task.status or '').lower() != 'graded'
        and attempts_used < max_attempts
    )
    return {
        'lesson_task_id': lesson_task.lesson_task_id,
        'task_id': lesson_task.task_id,
        'title': _task_display_title(task, fallback_title),
        'description': _task_room_description(task) if task else 'Условие задачи...',
        'answer': lesson_task.student_answer or (task.answer if task else ''),
        'answer_visible_to_student': bool(getattr(lesson_task, 'is_answer_visible_to_student', False)),
        'student_submission': lesson_task.student_submission or '',
        'starter_code': (task.starter_code if task and task.starter_code else '') or '',
        'hints': (task.hints if task and task.hints else []) or [],
        'teacher_comment': lesson_task.teacher_comment or '',
        'submission_correct': lesson_task.submission_correct,
        'status': lesson_task.status or 'pending',
        'visible_to_student': bool(getattr(lesson_task, 'is_visible_to_student', True)),
        'submission_enabled': bool(lesson and _is_task_submit_enabled(lesson, assignment_type)),
        'attempts_used': attempts_used,
        'max_attempts': max_attempts,
        'can_submit': can_submit,
    }


def _lesson_material_root(lesson_id: int) -> str:
    configured_root = (current_app.config.get('LESSON_UPLOAD_ROOT') or '').strip()
    # В production и sandbox /app/uploads подключён как persistent volume.
    base_root = configured_root or os.path.join(os.path.dirname(current_app.root_path), 'uploads', 'lessons')
    return os.path.join(base_root, str(int(lesson_id)))

def _record_lesson_task_attempt(lesson_task: LessonTask) -> None:
    """Записываем попытку сдачи (снимок) для LessonTask."""
    if not lesson_task:
        return
    try:
        last_no = (
            db.session.query(db.func.max(LessonTaskAttempt.attempt_no))
            .filter(LessonTaskAttempt.lesson_task_id == lesson_task.lesson_task_id)
            .scalar()
        )
        next_no = int(last_no or 0) + 1
    except Exception:
        next_no = 1

    attempt = LessonTaskAttempt(
        lesson_task_id=lesson_task.lesson_task_id,
        attempt_no=next_no,
        student_submission=lesson_task.student_submission,
        submission_files=lesson_task.submission_files,
        submission_correct=lesson_task.submission_correct,
        status=(lesson_task.status or 'submitted'),
    )
    db.session.add(attempt)


def _deduct_student_lesson_balance(lesson: Lesson) -> tuple[int, int, str] | None:
    """Backward-compatible wrapper; callers should complete via the lifecycle service."""
    return deduct_lesson_balance(lesson, source="legacy_completion_path")


def _sync_learning_item_status_for_lesson(lesson: Lesson) -> int:
    """Backward-compatible wrapper around canonical curriculum synchronization."""
    return sync_learning_item_status(lesson)

def _upsert_gradebook_from_lesson_review(lesson: Lesson, assignment_type: str, payload: dict, actor_user_id: int | None = None) -> None:
    """
    Создаём/обновляем запись журнала по итогу проверки урока (классная комната).
    Создаём только если итоговый статус = graded.
    """
    if not lesson:
        return
    if (payload.get('status') or '').strip().lower() != 'graded':
        return

    entry = GradebookEntry.query.filter_by(
        student_id=lesson.student_id,
        kind='lesson',
        lesson_id=lesson.lesson_id,
        category=(assignment_type or '').strip().lower() or None,
    ).first()

    title = lesson.topic or 'Урок'
    if assignment_type:
        at = (assignment_type or '').strip().lower()
        label_map = {'homework': 'ДЗ', 'classwork': 'КР', 'exam': 'Проверочная'}
        title = f"{title} · {label_map.get(at, at)}"

    if not entry:
        entry = GradebookEntry(
            student_id=lesson.student_id,
            kind='lesson',
            lesson_id=lesson.lesson_id,
            category=(assignment_type or '').strip().lower() or None,
            created_by_user_id=actor_user_id,
            title=title,
        )
        db.session.add(entry)

    entry.title = title
    entry.comment = (payload.get('notes') or '').strip() or None
    entry.score = payload.get('score', None)
    entry.max_score = payload.get('max_score', None)
    entry.grade_text = (payload.get('grade_text') or '').strip() or None
    entry.weight = payload.get('weight', 1) or 1


def _resolve_accessible_student_ids(scope: dict) -> list[int]:
    """
    Приводим data-scope к Student.student_id (потому что Lesson.student_id указывает на Students.student_id).
    В Enrollment/FamilyTie хранятся User.id ученика; маппим по user_id и fallback student_id==user.id.
    """
    if not scope or scope.get('can_see_all'):
        return []

    user_ids = scope.get('student_ids') or []
    if not user_ids:
        return []

    pk_ids = scope.get('student_pk_ids')
    if pk_ids is not None:
        return [int(sid) for sid in pk_ids if sid is not None]

    student_ids: list[int] = []
    try:
        by_user_id = Student.query.filter(Student.user_id.in_(user_ids)).all()
        student_ids.extend([s.student_id for s in by_user_id if s])
    except Exception as e:
        logger.warning(f"Failed to map scope user_ids->student_ids via user_id: {e}")

    seen = set()
    out: list[int] = []
    for sid in student_ids:
        if sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out

@lessons_bp.route('/lesson/<int:lesson_id>/edit', methods=['GET', 'POST'])
@login_required
def lesson_edit(lesson_id):
    """Редактирование урока"""
    lesson = Lesson.query.options(
        db.joinedload(Lesson.student),
        db.joinedload(Lesson.homework_tasks).joinedload(LessonTask.task)
    ).get_or_404(lesson_id)
    student = lesson.student
    if current_user.is_student() or current_user.is_parent():
        from flask import abort
        abort(403)
    if not current_user.is_admin() and not current_user.is_creator():
        from app.schedule.ownership_service import can_user_modify_lesson
        allowed, _reason = can_user_modify_lesson(current_user, lesson)
        if not allowed:
            from flask import abort
            abort(403)
    form = LessonForm(obj=lesson)
    
    if request.method == 'GET':
        user_tz = effective_timezone_name(current_user)
        form.timezone.data = user_tz
        
        if lesson.lesson_date:
            lesson_date_local = lesson_storage_to_local(lesson.lesson_date, user_tz)
            form.lesson_date.data = lesson_date_local.replace(tzinfo=None) if lesson_date_local else None

    if form.validate_on_submit():
        ensure_introductory_without_homework(form)
        
        lesson_date_local = form.lesson_date.data
        timezone = form.timezone.data
        
        if lesson_date_local.tzinfo is not None:
            lesson_date_local = lesson_date_local.replace(tzinfo=None)
        lesson.lesson_date = parse_local_lesson_datetime(
            lesson_date_local.strftime('%Y-%m-%d'),
            lesson_date_local.strftime('%H:%M'),
            timezone,
        )
        
        lesson.lesson_type = form.lesson_type.data
        lesson.duration = form.duration.data
        try:
            transition_lesson_status(
                lesson, form.status.data,
                source="lesson_edit_form",
                reason="teacher_saved_lesson_status",
                actor_user_id=getattr(current_user, "id", None),
            )
        except LessonLifecycleError as exc:
            db.session.rollback()
            flash(str(exc), "warning")
            return redirect(request.url)
        lesson.topic = form.topic.data
        lesson.notes = form.notes.data
        lesson.homework = form.homework.data
        lesson.homework_status = form.homework_status.data
        lesson.student_late = bool(getattr(form, 'student_late', None) and form.student_late.data)
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        
        audit_logger.log(
            action='update_lesson',
            entity='Lesson',
            entity_id=lesson_id,
            status='success',
            metadata={
                'student_id': lesson.student_id,
                'student_name': lesson.student.name if lesson.student else None,
                'lesson_type': lesson.lesson_type,
                'status': lesson.status
            }
        )
        
        flash(f'Урок обновлен!', 'success')
        return redirect(url_for('students.student_profile', student_id=student.student_id))

    homework_tasks = get_sorted_assignments(lesson, 'homework')
    classwork_tasks = get_sorted_assignments(lesson, 'classwork')

    return render_template('lesson_form.html', form=form, student=student, title='Редактировать урок',
                         is_new=False, lesson=lesson, homework_tasks=homework_tasks, classwork_tasks=classwork_tasks)

@lessons_bp.route('/lesson/<int:lesson_id>/view')
@login_required
def lesson_view(lesson_id):
    """Вход в страницу занятия (классная комната)."""
    mode = (request.args.get('mode') or '').strip().lower()
    if mode == 'edit':
        return redirect(url_for('lessons.lesson_edit', lesson_id=lesson_id))
    return lesson_classwork_view(lesson_id)


@lessons_bp.route('/lesson/<int:lesson_id>/classroom')
@login_required
def lesson_classroom_view(lesson_id):
    """Алиас для входа в классную комнату урока."""
    return lesson_classwork_view(lesson_id)

@lessons_bp.route('/lesson/<int:lesson_id>/delete', methods=['POST'])
@login_required
def lesson_delete(lesson_id):
    """Удаление урока"""
    try:
        if current_user.is_student() or current_user.is_parent():
            from flask import abort
            abort(403)
    except Exception:
        from flask import abort
        abort(403)

    try:
        can_delete = bool(
            (current_user.is_admin() or current_user.is_creator())
            or has_permission(current_user, 'tools.schedule')
            or has_permission(current_user, 'lesson.edit')
            or has_permission(current_user, 'lesson.create')
        )
    except Exception:
        can_delete = False

    if not can_delete:
        from flask import abort
        abort(403)

    lesson = Lesson.query.get_or_404(lesson_id)
    if not (current_user.is_admin() or current_user.is_creator()):
        from app.schedule.ownership_service import can_user_modify_lesson
        allowed, _reason = can_user_modify_lesson(current_user, lesson)
        if not allowed:
            from flask import abort
            abort(403)
    student_id = lesson.student_id
    student_name = lesson.student.name if lesson.student else None
    
    from app.schedule.routes import _purge_lessons_dependencies
    _purge_lessons_dependencies([lesson_id])
    db.session.delete(lesson)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise
    
    audit_logger.log(
        action='delete_lesson',
        entity='Lesson',
        entity_id=lesson_id,
        status='success',
        metadata={
            'student_id': student_id,
            'student_name': student_name,
            'lesson_type': lesson.lesson_type,
            'lesson_date': str(lesson.lesson_date)
        }
    )
    
    flash('Урок удален.', 'success')
    return redirect(url_for('students.student_profile', student_id=student_id))

@lessons_bp.route('/lesson/<int:lesson_id>/start', methods=['POST'])
@login_required
def lesson_start(lesson_id):
    """Начало урока: фиксируем started_at, опционально отмечаем опоздание."""
    from core.db_models import moscow_now
    lesson = Lesson.query.get_or_404(lesson_id)
    is_json = request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.content_type == 'application/json' or request.args.get('format') == 'json'

    # Проверяем права: только преподаватель-владелец урока или админ/создатель может начать урок
    from app.schedule.ownership_service import can_user_modify_lesson
    can_mod, _reason = can_user_modify_lesson(current_user, lesson)
    is_teacher = (
        current_user.is_admin()
        or current_user.is_creator()
        or bool(can_mod)
    )
    if not is_teacher:
        if is_json:
            return jsonify({'success': False, 'error': 'Только преподаватель может начать урок'}), 403
        abort(403)

    now = moscow_now()
    # Pass timezone-aware Moscow datetime directly so _moscow_naive normalizes
    # consistently to wall-clock Moscow time without subtracting UTC offset twice.
    transition_lesson_status(
        lesson, "in_progress",
        source="teacher_start_endpoint",
        reason="teacher_started_lesson",
        actor_user_id=getattr(current_user, "id", None),
        started_at=now,
    )
    mark_late = request.form.get('student_late') in ('1', 'true', 'on', 'yes')
    if not mark_late and request.is_json:
        payload = request.get_json(silent=True) or {}
        mark_late = bool(payload.get('student_late'))
    if mark_late:
        lesson.student_late = True
    elif lesson.lesson_date:
        try:
            from datetime import timedelta
            ld = lesson.lesson_date
            if getattr(ld, 'tzinfo', None) is None:
                ld_utc = ld.replace(tzinfo=MOSCOW_TZ).astimezone(dt_timezone.utc)
            else:
                ld_utc = ld.astimezone(dt_timezone.utc)
            if now > ld_utc + timedelta(minutes=15):
                lesson.student_late = True
            else:
                lesson.student_late = False
        except Exception:
            pass
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        if is_json:
            return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
        raise
    try:
        from app.telegram.notifications import notify_lesson_started_for_lesson
        notify_lesson_started_for_lesson(int(lesson.lesson_id), actor_user_id=current_user.id)
    except Exception:
        logger.warning('notify_lesson_started_for_lesson after lesson_start failed', exc_info=True)

    try:
        from app.lessons.lesson_socket import emit_lesson_studio_updated
        emit_lesson_studio_updated(
            lesson.lesson_id,
            _lesson_studio_state_for_viewer(_lesson_studio_state(lesson), is_teacher=False),
            status=getattr(lesson, 'status', None),
        )
    except Exception:
        logger.warning('emit_lesson_studio_updated after lesson_start failed', exc_info=True)

    if is_json:
        return jsonify({
            'success': True,
            'status': lesson.status,
            'started_at': lesson.started_at.isoformat() if lesson.started_at else None
        })

    flash('Урок начат!', 'success')
    return redirect(url_for('lessons.lesson_interactive_room', lesson_id=lesson.lesson_id))

@lessons_bp.route('/lesson/<int:lesson_id>/complete', methods=['POST'])
@login_required
def lesson_complete(lesson_id):
    """Explicit teacher confirmation of a conducted lesson; completion bills once."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Подтвердить проведение урока может только преподаватель'}), 403

    payload = request.get_json(silent=True) if request.is_json else request.form
    payload = payload or {}
    confirmed = payload.get('confirm_conducted') in (True, 1, '1', 'true', 'on', 'yes')
    confirmation_reason = str(payload.get('confirmation_reason') or '').strip()
    if not confirmed:
        return jsonify({
            'success': False,
            'error': 'Подтвердите факт проведения занятия отдельно от закрытия комнаты и сохранения итогов.',
        }), 400
    if len(confirmation_reason) < 8:
        return jsonify({
            'success': False,
            'error': 'Укажите короткое основание подтверждения проведения (не менее 8 символов).',
        }), 400
    if len(confirmation_reason) > 200:
        return jsonify({'success': False, 'error': 'Основание подтверждения не должно превышать 200 символов.'}), 400
    if lesson.status == 'planned':
        return jsonify({'success': False, 'error': 'Сначала начните урок в Lesson Room.'}), 409
    if lesson.status == 'cancelled':
        return jsonify({'success': False, 'error': 'Отменённый урок нельзя подтвердить как проведённый.'}), 409
    if lesson.status == 'in_progress' and not _lesson_studio_state(lesson).get('room_work_closed'):
        return jsonify({
            'success': False,
            'error': 'Сначала завершите работу в Lesson Room. Это отдельно остановит таймер и не спишет занятия.',
        }), 409

    try:
        transitioned, balance_notice = transition_lesson_status(
            lesson, 'completed',
            source='teacher_conducted_confirmation',
            reason='teacher_confirmed_conducted_lesson',
            actor_user_id=getattr(current_user, 'id', None),
            conducted_confirmation_reason=confirmation_reason,
        )
    except LessonLifecycleError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 409

    try:
        db.session.commit()
        if transitioned and balance_notice and lesson.student and lesson.student.user_id:
            try:
                from app.telegram.notifications import notify_lesson_balance_changed
                before, after, reason = balance_notice
                notify_lesson_balance_changed(
                    student_user_id=int(lesson.student.user_id),
                    before=before,
                    after=after,
                    reason=reason,
                    source='lesson',
                )
            except Exception:
                    logger.warning('Could not notify lesson balance change after commit for lesson %s', lesson_id, exc_info=True)
        if transitioned:
            try:
                from app.telegram.notifications import notify_lesson_finished_for_teacher
                notify_lesson_finished_for_teacher(
                    lesson_id=int(lesson.lesson_id),
                    teacher_user_id=int(current_user.id) if current_user and getattr(current_user, 'id', None) else None,
                )
            except Exception:
                logger.warning('Could not notify teacher about homework note for lesson %s', lesson_id, exc_info=True)
    except Exception as e:
        db.session.rollback()
        raise
    try:
        from app.lessons.lesson_socket import emit_lesson_studio_updated
        emit_lesson_studio_updated(
            lesson.lesson_id,
            _lesson_studio_state_for_viewer(_lesson_studio_state(lesson), is_teacher=False),
            status=lesson.status,
        )
    except Exception:
        logger.warning('emit_lesson_studio_updated after lesson_complete failed', exc_info=True)
    if request.is_json:
        return jsonify({
            'success': True,
            'status': lesson.status,
            'transitioned': transitioned,
            'balance_charged': bool(transitioned and balance_notice),
            'balance_before': balance_notice[0] if transitioned and balance_notice else None,
            'balance_after': balance_notice[1] if transitioned and balance_notice else None,
            'redirect_url': url_for('students.student_profile', student_id=lesson.student_id),
        })
    flash('Факт проведения подтверждён. Баланс списан только при первом завершении.', 'success')
    return redirect(url_for('students.student_profile', student_id=lesson.student_id))

def auto_complete_overdue_lessons():
    """Фиксирует истечение таймера; подтверждение проведения остаётся ручным."""
    from core.db_models import moscow_now
    observed_at = moscow_now()
    lesson_ids = [
        row[0]
        for row in (
            db.session.query(Lesson.lesson_id)
            .filter(
                Lesson.status == 'in_progress',
                Lesson.started_at.isnot(None),
            )
            .all()
        )
    ]
    # Close the read transaction immediately before per-row locking.
    db.session.rollback()
    if not lesson_ids:
        return 0

    is_sqlite = db.engine.dialect.name == 'sqlite'
    count = 0
    for lesson_id in lesson_ids:
        try:
            q = Lesson.query.filter(
                Lesson.lesson_id == lesson_id,
                Lesson.status == 'in_progress',
                Lesson.started_at.isnot(None),
            )
            if not is_sqlite:
                q = q.with_for_update(skip_locked=True)
            lesson = q.first()
            if not lesson or not record_lesson_timer_elapsed(lesson, now=observed_at):
                db.session.rollback()
                continue
            db.session.commit()
            count += 1
        except Exception as e:
            db.session.rollback()
            logger.warning("Could not record elapsed timer for lesson %s: %s", lesson_id, e)
    return count


@lessons_bp.route('/lesson/<int:lesson_id>/homework-tasks')
@login_required
def lesson_homework_view(lesson_id):
    if current_user.is_student():
        return redirect(url_for('assignments.submissions_list'))
    """Домашние задания выдаются через раздел «Задания». Редирект на создание работы по уроку."""
    params = {
        'source': 'lesson',
        'lesson_id': lesson_id,
        'assignment_type': 'homework',
    }
    from app.ai_lab.database_safety import has_verified_safe_ai_lab_db
    if has_verified_safe_ai_lab_db():
        from app.ai_lab.course_adapter import _allowed_copy_ids
        lesson = Lesson.query.get_or_404(lesson_id)
        course_id = int(lesson.learning_trajectory_id or 0)
        if course_id in _allowed_copy_ids():
            params['synthetic_course_id'] = course_id
    return redirect(url_for(
        'assignments.assignment_create',
        **params,
    ))

@lessons_bp.route('/api/lesson_room/check_task', methods=['POST'])
@login_required
def check_lesson_room_task_api():
    """API автопроверки ответа для интерактивной комнаты урока."""
    data = request.get_json(silent=True) or {}
    lesson_id = data.get('lesson_id')
    task_order = data.get('task_id')
    answer = (data.get('answer') or '').strip()

    if not lesson_id:
        return jsonify({'ok': False, 'error': 'Параметр lesson_id не указан'}), 400

    lesson = Lesson.query.get(lesson_id)
    if not lesson:
        return jsonify({'ok': False, 'error': 'Урок не найден'}), 404

    classwork_tasks = get_sorted_assignments(lesson, 'classwork')
    target_task = None
    if task_order and isinstance(task_order, int) and 1 <= task_order <= len(classwork_tasks):
        target_task = classwork_tasks[task_order - 1]
    elif classwork_tasks:
        target_task = classwork_tasks[0]

    if not target_task:
        return jsonify({'ok': False, 'error': 'В комнате нет задания для проверки.'}), 409

    expected = (getattr(target_task, 'student_answer', None) or (target_task.task.answer if target_task.task else '')) or ''
    target_task.student_submission = answer

    if expected:
        norm_sub = normalize_answer_value(answer)
        norm_exp = normalize_answer_value(expected)
        is_correct = (norm_sub == norm_exp) and bool(norm_exp)
    else:
        is_correct = True

    target_task.submission_correct = is_correct
    target_task.status = 'submitted'
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error saving task check answer: {e}")

    return jsonify({
        'ok': True,
        'is_correct': is_correct,
        'message': 'Ответ верный 🎉' if is_correct else 'Неверно, попробуйте еще раз'
    })


@lessons_bp.route('/api/lessons/<int:lesson_id>/board-summary', methods=['GET'])
@login_required
def get_lesson_board_summary_api(lesson_id: int):
    """Возвращает актуальный конспект (доску) онлайн-урока в режиме только для чтения."""
    try:
        lesson, role = _whiteboard_access(lesson_id)
    except Exception:
        abort(403)

    from app.lessons.lesson_socket import (
        _load_cached_board_strokes,
        _load_cached_board_pages,
        _load_cached_board_active_page,
    )
    strokes = list(_load_cached_board_strokes(lesson_id).values())
    pages = _load_cached_board_pages(lesson_id)
    active_page_id = _load_cached_board_active_page(lesson_id)

    clean_strokes = []
    for s in strokes:
        if isinstance(s, dict):
            if role != 'teacher' and s.get('layer') == 'teacher':
                continue
            cp = dict(s)
            cp.pop('_cacheCanvas', None)
            cp.pop('_cacheOrigin', None)
            clean_strokes.append(cp)

    return jsonify({
        'success': True,
        'lesson_id': lesson_id,
        'title': getattr(lesson, 'title', None) or getattr(lesson, 'topic', None) or f"Урок #{lesson_id}",
        'pages': pages,
        'active_page_id': active_page_id,
        'strokes': clean_strokes,
    })


def _lesson_studio_is_teacher() -> bool:
    from flask import session
    if not current_user or not current_user.is_authenticated:
        return False
    active_role = session.get('sandbox_role') or session.get('role') or getattr(current_user, 'role', '')
    if active_role == 'student':
        return False
    return bool(
        active_role in {'teacher', 'tutor', 'admin', 'creator'} or
        current_user.is_admin() or
        current_user.is_creator() or
        getattr(current_user, 'role', '') in {'teacher', 'tutor'}
    )


def _lesson_studio_access(lesson: Lesson) -> None:
    from app.lessons.lesson_socket import is_user_banned_from_lesson
    if not _lesson_studio_is_teacher() and current_user.is_authenticated:
        if is_user_banned_from_lesson(lesson.lesson_id, current_user.id):
            abort(403)
    student = lesson.student
    if current_user.is_admin() or current_user.is_creator():
        return
    if current_user.is_student():
        allowed = bool(_get_current_lesson_student(lesson))
    elif current_user.is_parent():
        allowed = can_user_access_student(current_user, student_user_id=getattr(student, 'user_id', None), student_platform_id=getattr(student, 'student_id', None))
    else:
        from app.schedule.ownership_service import can_user_view_lesson
        allowed, _reason = can_user_view_lesson(current_user, lesson)
    if not allowed:
        abort(403)


def _default_lesson_studio_state(lesson: Lesson) -> dict:
    duration_minutes = max(15, int(getattr(lesson, 'duration', 60) or 60))
    preparation_minutes = max(5, round(duration_minutes * 0.15))
    reflection_minutes = max(5, round(duration_minutes * 0.15))
    practice_minutes = max(5, duration_minutes - preparation_minutes - reflection_minutes)
    return {
        'info': {
            'goals': [],
            'teacher_intro': '',
            'updated_at': None,
        },
        'phase': 'preparation', 'active_task_id': None, 'active_pane': 'work', 'follow_student': False,
        'timer': {'mode': 'phase', 'seconds': preparation_minutes * 60, 'running': False, 'updated_at': None},
        'phase_timers': {
            'preparation': preparation_minutes * 60,
            'practice': practice_minutes * 60,
            'reflection': reflection_minutes * 60,
        },
        'phase_durations': {
            'preparation': preparation_minutes * 60,
            'practice': practice_minutes * 60,
            'reflection': reflection_minutes * 60,
        },
        'agenda': [
            {'id': 'warmup', 'title': 'Старт и цель урока', 'done': False},
            {'id': 'practice', 'title': 'Практика и разбор задач', 'done': False},
            {'id': 'reflection', 'title': 'Рефлексия и план до следующего урока', 'done': False},
        ],
        'student_signal': None, 'teacher_private_note': '',
        'student_checkpoint': {'understanding': None, 'blocker': '', 'submitted_at': None},
        'guidance': {'next_step': '', 'hints': [], 'updated_at': None},
        'board': {'strokes': [], 'revision': 0, 'updated_at': None},
        'outcome': {'completed': [], 'repeat': [], 'homework': '', 'published': False},
        'room_work_closed': False,
        'room_work_closed_at': None,
        'room_work_closed_by_user_id': None,
        'theory_os': {'fragments': [], 'active_id': None, 'follow': False, 'focus': None},
        'video_provider': 'daily',
        'backup_call_url': '',
    }


def _lesson_studio_state(lesson: Lesson) -> dict:
    state = _default_lesson_studio_state(lesson)
    review_summaries = getattr(lesson, 'review_summaries', None) or {}
    stored = review_summaries.get('_studio') if isinstance(review_summaries, dict) else None
    if isinstance(stored, dict):
        state.update({key: value for key, value in stored.items() if key in state})
        if not isinstance(stored.get('phase_durations'), dict):
            state['phase_durations'] = dict(state['phase_timers'])
        # Состояния, созданные до появления отдельных таймеров этапов, не должны
        # продолжать показывать один общий таймер на весь урок.
        if not isinstance(stored.get('phase_timers'), dict):
            state['timer'] = {
                'mode': 'phase',
                'seconds': state['phase_timers'].get(state.get('phase'), state['phase_timers']['preparation']),
                'running': False,
                'updated_at': None,
            }
    info = state.get('info') if isinstance(state.get('info'), dict) else {}
    raw_goals = info.get('goals') if isinstance(info.get('goals'), list) else []
    state['info'] = {
        'goals': [str(goal).strip()[:500] for goal in raw_goals if str(goal).strip()][:20],
        'teacher_intro': str(info.get('teacher_intro') or '').strip()[:10_000],
        'updated_at': info.get('updated_at'),
    }
    return state


def _lesson_studio_state_for_viewer(state: dict, *, is_teacher: bool, include_board: bool = False) -> dict:
    """Never serialize private teacher context or multi-MB legacy board strokes into viewer HTML/state."""
    visible = dict(state or {})
    if not include_board:
        visible.pop('board', None)
    if not is_teacher:
        visible.pop('teacher_private_note', None)
        theory = visible.get('theory_os')
        if isinstance(theory, dict):
            visible['theory_os'] = {**theory, 'fragments': [fragment for fragment in theory.get('fragments', []) if isinstance(fragment, dict) and fragment.get('revealed')]}
    return visible


def _lesson_studio_course_id(lesson: Lesson) -> int | None:
    """Определяет курс урока без доверия параметрам браузера.

    У старых уроков exam_course_id может быть пустым. В этом случае Studio
    использует активный курс платформы — так же, как основной раздел теории.
    """
    if getattr(lesson, 'exam_course_id', None):
        return int(lesson.exam_course_id)
    active_course = Course.query.filter_by(is_active=True).order_by(Course.id).first()
    return active_course.id if active_course else None


def _save_lesson_studio_state(lesson: Lesson, state: dict) -> None:
    from app.lessons.lesson_socket import _lock_and_get_lesson, _lesson_operation_locks
    from threading import RLock
    operation_lock = _lesson_operation_locks.setdefault(lesson.lesson_id, RLock())
    with operation_lock:
        target_lesson = _lock_and_get_lesson(lesson.lesson_id) or lesson
        summaries = dict(getattr(target_lesson, 'review_summaries', None) or {})
        summaries['_studio'] = state
        target_lesson.review_summaries = summaries
        flag_modified(target_lesson, 'review_summaries')
        db.session.commit()
    from app.lessons.lesson_socket import (
        emit_lesson_private_note_updated,
        emit_lesson_studio_updated,
    )
    emit_lesson_studio_updated(
        lesson.lesson_id,
        _lesson_studio_state_for_viewer(state, is_teacher=False),
        status=getattr(lesson, 'status', None),
    )
    emit_lesson_private_note_updated(lesson.lesson_id, state.get('teacher_private_note') or '')


@lessons_bp.route('/lesson/<int:lesson_id>/studio/state')
@login_required
def lesson_studio_state_get(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    is_teacher = _lesson_studio_is_teacher()
    return jsonify({'success': True, 'state': _lesson_studio_state_for_viewer(_lesson_studio_state(lesson), is_teacher=is_teacher), 'is_teacher': is_teacher})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/state', methods=['POST'])
@login_required
def lesson_studio_state_save(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Управлять сценарием урока может только преподаватель'}), 403
    payload = request.get_json(silent=True) or {}
    state = _lesson_studio_state(lesson)
    for key in ('info', 'phase', 'active_task_id', 'active_theory_block_id', 'active_pane', 'follow_student', 'timer', 'phase_timers', 'phase_durations', 'agenda', 'teacher_private_note', 'guidance', 'outcome', 'video_provider', 'backup_call_url'):
        if key in payload:
            state[key] = payload[key]
    if state.get('video_provider') not in {'daily', 'jitsi', 'external'}:
        state['video_provider'] = 'daily'
    if not isinstance(state.get('backup_call_url'), str):
        state['backup_call_url'] = ''
    else:
        state['backup_call_url'] = state['backup_call_url'][:500].strip()
    info = state.get('info')
    if not isinstance(info, dict):
        return jsonify({'success': False, 'error': 'Некорректная информация об уроке'}), 400
    goals = info.get('goals') if isinstance(info.get('goals'), list) else []
    if len(goals) > 20 or any(len(str(goal).strip()) > 500 for goal in goals):
        return jsonify({'success': False, 'error': 'Слишком много или слишком длинные цели урока'}), 400
    state['info'] = {
        'goals': [str(goal).strip() for goal in goals if str(goal).strip()][:20],
        'teacher_intro': str(info.get('teacher_intro') or '').strip()[:10_000],
        'updated_at': moscow_now().isoformat(),
    }
    guidance = state.get('guidance')
    phase_timers = state.get('phase_timers')
    phase_durations = state.get('phase_durations')
    if not isinstance(state.get('timer'), dict) or not isinstance(state.get('agenda'), list) or len(state['agenda']) > 30:
        return jsonify({'success': False, 'error': 'Некорректное состояние урока'}), 400
    if not isinstance(guidance, dict):
        return jsonify({'success': False, 'error': 'Некорректные подсказки преподавателя'}), 400
    if state.get('phase') not in {'preparation', 'practice', 'reflection'}:
        return jsonify({'success': False, 'error': 'Некорректный этап урока'}), 400
    if state.get('active_pane') not in {'control', 'work', 'board', 'meeting', 'materials', 'theory', 'scenario', 'outcome'} or not isinstance(state.get('follow_student'), bool):
        return jsonify({'success': False, 'error': 'Некорректная синхронизация интерфейса'}), 400
    theory_block_id = state.get('active_theory_block_id')
    if theory_block_id is not None:
        try:
            theory_block_id = int(theory_block_id)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Некорректный материал теории'}), 400
        lesson_course_id = _lesson_studio_course_id(lesson)
        if not lesson_course_id or not TheoryBlock.query.filter_by(id=theory_block_id, course_id=lesson_course_id).first():
            return jsonify({'success': False, 'error': 'Материал теории не относится к курсу урока'}), 400
        state['active_theory_block_id'] = theory_block_id
    default_phase_durations = {'preparation': 900, 'practice': 1800, 'reflection': 900}
    phase_timers = phase_timers if isinstance(phase_timers, dict) else {}
    phase_durations = phase_durations if isinstance(phase_durations, dict) else {}
    normalized_phase_timers, normalized_phase_durations = {}, {}
    for phase in ('preparation', 'practice', 'reflection'):
        raw_duration = phase_durations.get(phase)
        try:
            duration_seconds = int(default_phase_durations.get(phase, 900) if raw_duration is None else raw_duration)
        except (TypeError, ValueError):
            duration_seconds = default_phase_durations.get(phase, 900)
        raw_seconds = phase_timers.get(phase)
        try:
            seconds = int(duration_seconds if raw_seconds is None else raw_seconds)
        except (TypeError, ValueError):
            seconds = duration_seconds
        duration_seconds = max(60, min(duration_seconds, 4 * 60 * 60))
        seconds = max(0, min(seconds, 4 * 60 * 60))
        normalized_phase_timers[phase] = seconds
        normalized_phase_durations[phase] = duration_seconds
    state['phase_timers'] = normalized_phase_timers
    state['phase_durations'] = normalized_phase_durations
    timer = state.get('timer') if isinstance(state.get('timer'), dict) else {}
    raw_timer_seconds = timer.get('seconds')
    try:
        timer_seconds = int(900 if raw_timer_seconds is None else raw_timer_seconds)
    except (TypeError, ValueError):
        timer_seconds = 900
    timer_seconds = max(0, min(timer_seconds, 4 * 60 * 60))
    state['timer'] = {
        'mode': 'phase',
        'seconds': timer_seconds,
        'running': bool(timer.get('running', False)),
        'updated_at': moscow_now().isoformat(),
        'completed_at': timer.get('completed_at') if timer_seconds == 0 else None,
    }
    next_step = str(guidance.get('next_step') or '').strip()
    hints = guidance.get('hints') or []
    if not isinstance(hints, list) or len(next_step) > 2_000 or len(hints) > 10:
        return jsonify({'success': False, 'error': 'Некорректные подсказки преподавателя'}), 400
    state['guidance'] = {
        'next_step': next_step,
        'hints': [str(hint).strip() for hint in hints if str(hint).strip()][:10],
        'updated_at': moscow_now().isoformat(),
    }
    _save_lesson_studio_state(lesson, state)
    return jsonify({'success': True, 'state': _lesson_studio_state_for_viewer(state, is_teacher=_lesson_studio_is_teacher())})


def _normalize_lesson_board_stroke(raw_stroke: object) -> dict | None:
    if not isinstance(raw_stroke, dict):
        return None
    tool = str(raw_stroke.get('tool') or 'pen').strip().lower()
    if tool not in {'pen', 'eraser', 'line', 'rectangle', 'ellipse', 'text', 'image'}:
        return None
    raw_points = raw_stroke.get('points')
    # A click with an eraser is a valid action: it removes a small area just
    # like a short drag. Requiring a second move event made browsers that
    # coalesce pointer events reject the stroke on pointerup.
    minimum_points = 1 if tool in {'text', 'image', 'eraser'} else 2
    if not isinstance(raw_points, list) or not minimum_points <= len(raw_points) <= 1200:
        return None
    points = []
    for raw_point in raw_points:
        if not isinstance(raw_point, dict):
            return None
        try:
            x, y = float(raw_point.get('x')), float(raw_point.get('y'))
        except (TypeError, ValueError):
            return None
        if not -1000000 <= x <= 1000000 or not -1000000 <= y <= 1000000:
            return None
        points.append({'x': round(x, 5), 'y': round(y, 5)})
    color = str(raw_stroke.get('color') or '#312E81').lower()
    if color not in {'#312e81', '#0f172a', '#dc2626', '#2563eb', '#059669', '#ea580c'}:
        color = '#312e81'
    try:
        width = int(raw_stroke.get('width', 4))
    except (TypeError, ValueError):
        width = 4
    coordinate_space = str(raw_stroke.get('coordinate_space') or '').strip().lower()
    if coordinate_space not in {'canvas', 'relative'}:
        # Earlier board records used 0..1 coordinates. Preserve them as relative
        # rather than guessing from the first point in the browser.
        coordinate_space = 'relative' if all(abs(point['x']) <= 1 and abs(point['y']) <= 1 for point in points) else 'canvas'
    stroke = {
        'tool': tool,
        'points': points,
        'color': color,
        'width': max(1, min(width, 48)),
        'coordinate_space': coordinate_space,
    }
    if tool == 'text':
        text_value = str(raw_stroke.get('text') or '').strip()
        if not text_value or len(text_value) > 500:
            return None
        stroke['text'] = text_value
    if tool == 'image':
        image_url = str(raw_stroke.get('url') or '').strip()
        if not image_url.startswith('/files/lessons/'):
            return None
        try:
            image_width = float(raw_stroke.get('image_width', .25))
            image_height = float(raw_stroke.get('image_height', .25))
        except (TypeError, ValueError):
            return None
        stroke.update({'url': image_url, 'image_width': image_width, 'image_height': image_height})
    return stroke


@lessons_bp.route('/lesson/<int:lesson_id>/studio/board', methods=['POST'])
@login_required
def lesson_studio_board_update(lesson_id: int):
    """Append or clear a shared drawing stroke for the individual lesson board."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    payload = request.get_json(silent=True) or {}
    action = str(payload.get('action') or 'append').strip().lower()
    state = _lesson_studio_state(lesson)
    board = state.get('board') if isinstance(state.get('board'), dict) else {'strokes': [], 'revision': 0}
    strokes = board.get('strokes') if isinstance(board.get('strokes'), list) else []
    if action == 'clear':
        if not _lesson_studio_is_teacher():
            return jsonify({'success': False, 'error': 'Очищать доску может только преподаватель'}), 403
        strokes = []
    elif action == 'rewrite':
        if not _lesson_studio_is_teacher() and state.get('follow_student'):
            return jsonify({'success': False, 'error': 'Нет прав'}), 403
        new_strokes = payload.get('strokes', [])
        if isinstance(new_strokes, list):
            strokes = []
            for s in new_strokes:
                ns = _normalize_lesson_board_stroke(s)
                if ns: strokes.append(ns)
    elif action == 'undo':
        if len(strokes) > 0:
            strokes.pop()
    elif action in {'append', 'append_batch'}:
        raw_strokes = [payload.get('stroke')] if action == 'append' else payload.get('strokes')
        if not isinstance(raw_strokes, list) or not raw_strokes:
            return jsonify({'success': False, 'error': 'Некорректный штрих доски'}), 400
        normalized_strokes = []
        author = 'teacher' if _lesson_studio_is_teacher() else 'student'
        for raw_stroke in raw_strokes:
            stroke = _normalize_lesson_board_stroke(raw_stroke)
            if not stroke:
                return jsonify({'success': False, 'error': 'Некорректный штрих доски'}), 400
            stroke['author'] = author
            normalized_strokes.append(stroke)
        strokes = [*strokes, *normalized_strokes]
    else:
        return jsonify({'success': False, 'error': 'Неизвестное действие доски'}), 400
    try:
        revision = int(board.get('revision') or 0) + 1
    except (TypeError, ValueError):
        revision = 1
    state['board'] = {'strokes': strokes, 'revision': revision, 'updated_at': moscow_now().isoformat()}
    _save_lesson_studio_state(lesson, state)
    return jsonify({'success': True, 'board': state['board']})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/board/image', methods=['POST'])
@login_required
def lesson_studio_board_image(lesson_id: int):
    """Store a board image as a lesson material, then let the board reference only that local URL."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'success': False, 'error': 'Выберите изображение'}), 400
    try:
        from PIL import Image
        with Image.open(file.stream) as image:
            image.verify()
        file.stream.seek(0)
    except Exception:
        return jsonify({'success': False, 'error': 'Файл не является корректным изображением'}), 400
    try:
        filename, file_path, _size = save_uploaded_file(
            file=file,
            base_folder=_lesson_material_root(lesson_id),
            allowed_exts={'png', 'jpg', 'jpeg', 'webp', 'gif'},
            max_bytes=8 * 1024 * 1024,
        )
    except Exception as exc:
        return jsonify({'success': False, 'error': f'Не удалось загрузить изображение: {exc}'}), 400
    stored_name = os.path.basename(file_path)
    return jsonify({'success': True, 'name': filename, 'url': url_for('uploads.lesson_file', lesson_id=lesson_id, stored_name=stored_name)})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/pointer', methods=['POST'])
@login_required
def lesson_studio_pointer(lesson_id: int):
    """Broadcast an ephemeral cursor/laser signal; it is deliberately never stored in lesson history."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    payload = request.get_json(silent=True) or {}
    kind = str(payload.get('kind') or 'cursor').strip().lower()
    if kind not in {'cursor', 'laser'}:
        return jsonify({'success': False, 'error': 'Неизвестный указатель'}), 400
    try:
        x, y = float(payload.get('x')), float(payload.get('y'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Некорректная позиция указателя'}), 400
    if not 0 <= x <= 1 or not 0 <= y <= 1:
        return jsonify({'success': False, 'error': 'Некорректная позиция указателя'}), 400
    from app.lessons.lesson_socket import emit_lesson_studio_pointer
    emit_lesson_studio_pointer(lesson_id, {
        'kind': kind, 'x': round(x, 5), 'y': round(y, 5),
        'author': 'teacher' if _lesson_studio_is_teacher() else 'student',
        'name': current_user.username or ('Преподаватель' if _lesson_studio_is_teacher() else 'Ученик'),
    })
    return jsonify({'success': True})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/signal', methods=['POST'])
@login_required
def lesson_studio_signal(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not current_user.is_student() or not _get_current_lesson_student(lesson):
        return jsonify({'success': False, 'error': 'Сигнал доступен только ученику этого урока'}), 403
    signal = (request.get_json(silent=True) or {}).get('signal')
    if signal not in {'need_hint', 'need_pause', 'ready', None}:
        return jsonify({'success': False, 'error': 'Неизвестный сигнал'}), 400
    state = _lesson_studio_state(lesson)
    state['student_signal'] = signal
    _save_lesson_studio_state(lesson, state)
    return jsonify({'success': True, 'state': _lesson_studio_state_for_viewer(state, is_teacher=False)})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/checkpoint', methods=['POST'])
@login_required
def lesson_studio_checkpoint(lesson_id: int):
    """Save a short individual self-assessment without turning the lesson into a chat."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not current_user.is_student() or not _get_current_lesson_student(lesson):
        return jsonify({'success': False, 'error': 'Самооценка доступна только ученику этого урока'}), 403
    payload = request.get_json(silent=True) or {}
    understanding = payload.get('understanding')
    try:
        understanding = int(understanding)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Выберите уровень понимания'}), 400
    if understanding not in {1, 2, 3, 4, 5}:
        return jsonify({'success': False, 'error': 'Уровень понимания должен быть от 1 до 5'}), 400
    blocker = str(payload.get('blocker') or '').strip()
    if len(blocker) > 1_000:
        return jsonify({'success': False, 'error': 'Комментарий слишком длинный'}), 400
    state = _lesson_studio_state(lesson)
    state['student_checkpoint'] = {
        'understanding': understanding,
        'blocker': blocker,
        'submitted_at': moscow_now().isoformat(),
    }
    _save_lesson_studio_state(lesson, state)
    return jsonify({'success': True, 'state': _lesson_studio_state_for_viewer(state, is_teacher=False)})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/finish', methods=['POST'])
@login_required
def lesson_studio_finish(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Завершить урок может только преподаватель'}), 403
    payload = request.get_json(silent=True) or {}
    state = _lesson_studio_state(lesson)
    action = str(payload.get('action') or '').strip().lower()
    actor_id = getattr(current_user, 'id', None)
    if action == 'close_room':
        if not state.get('room_work_closed'):
            state['room_work_closed'] = True
            state['room_work_closed_at'] = moscow_now().isoformat()
            state['room_work_closed_by_user_id'] = actor_id
            state['phase'] = 'reflection'
            timer = state.get('timer') if isinstance(state.get('timer'), dict) else {}
            timer['running'] = False
            state['timer'] = timer
            record_lesson_event(
                lesson,
                action='lesson.room_work_closed',
                source='lesson_room',
                reason='Комната закрыта отдельно от подтверждения проведения урока.',
                actor_user_id=actor_id,
                metadata={'lesson_status_at_close': lesson.status},
                event_key=f'room_work_closed:{lesson.lesson_id}',
            )
            _save_lesson_studio_state(lesson, state)
        return jsonify({
            'success': True, 'action': 'room_closed', 'room_work_closed': True,
            'status': lesson.status, 'balance_deducted': bool(lesson.balance_deducted),
            'state': _lesson_studio_state_for_viewer(state, is_teacher=True),
        })
    if action != 'save_outcome':
        return jsonify({'success': False, 'error': 'Выберите действие: закрыть работу в комнате или отдельно сохранить педагогический итог.'}), 400

    outcome = payload.get('outcome') if isinstance(payload.get('outcome'), dict) else {}
    completed = [str(item).strip()[:500] for item in (outcome.get('completed') or []) if str(item).strip()][:30]
    repeat = [str(item).strip()[:500] for item in (outcome.get('repeat') or []) if str(item).strip()][:30]
    homework = str(outcome.get('homework') or '').strip()[:10_000]
    private_note = str(outcome.get('private_note') or '').strip()[:10_000]
    if not (completed or repeat or homework):
        return jsonify({'success': False, 'error': 'Педагогический итог пуст. Заполните освоенные темы, вопросы для повтора или домашнее задание.'}), 400
    state['outcome'] = {
        'completed': completed,
        'repeat': repeat,
        'homework': homework,
        'published': True,
    }
    if private_note:
        state['teacher_private_note'] = private_note
    lesson.homework = homework or lesson.homework
    outcome_text = '\n'.join(
        part for part in (
            'Итог индивидуального урока:',
            ('Освоено: ' + '; '.join(completed)) if completed else '',
            ('Повторить: ' + '; '.join(repeat)) if repeat else '',
            ('Домашнее задание: ' + homework) if homework else '',
        ) if part
    )
    if outcome_text and outcome_text not in (lesson.notes or ''):
        lesson.notes = ((lesson.notes or '').rstrip() + '\n\n' + outcome_text).strip()
    structured_outcome = LessonOutcome.query.filter_by(lesson_id=lesson.lesson_id).first()
    if not structured_outcome:
        structured_outcome = LessonOutcome(lesson_id=lesson.lesson_id, created_by_user_id=actor_id)
        db.session.add(structured_outcome)
    structured_outcome.homework_assigned = bool(homework)
    structured_outcome.teacher_note = private_note or None
    # Сохраняем именно тот контент и набор материалов, который был доступен
    # на момент завершения: будущие изменения живых ссылок не меняют историю.
    structured_outcome.content_snapshot = {
        'topic': lesson.topic,
        'content': lesson.content,
        'content_blocks': lesson.content_blocks,
        'materials': lesson.materials,
        'review_summaries': lesson.review_summaries,
        'task_ids': [item.task_id for item in lesson.homework_tasks],
    }
    db.session.flush()
    record_lesson_outcome_saved(
        lesson, structured_outcome.outcome_id,
        actor_user_id=actor_id,
        covered_count=len(completed),
        repeat_count=len(repeat),
    )
    # Если занятие привязано к курсу ученика — запускаем адаптивный движок
    if lesson.learning_trajectory_id:
        try:
            from app.courses.adaptive_engine import CourseAdaptiveEngine
            course = LearningTrajectory.query.get(lesson.learning_trajectory_id)
            if course:
                CourseAdaptiveEngine.apply_lesson_adaptation(
                    course=course,
                    lesson=lesson,
                    outcome=structured_outcome,
                    trigger_replan=False,
                )
        except Exception as adapt_err:
            logger.warning(f"Failed to auto-adapt course from studio finish: {adapt_err}")

    try:
        _save_lesson_studio_state(lesson, state)
    except Exception as exc:
        db.session.rollback()
        logger.exception('Unable to save lesson outcome')
        return jsonify({'success': False, 'error': 'Не удалось сохранить педагогический итог'}), 500
    try:
        notify_student_and_parents(
            lesson.student,
            kind='lesson_outcome_published',
            title='Педагогический итог занятия сохранён',
            body=outcome_text or None,
            link_url=url_for('lessons.lesson_interactive_room', lesson_id=lesson.lesson_id),
            meta={'lesson_id': lesson.lesson_id, 'studio_outcome': True},
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        logger.warning('Unable to send lesson studio outcome notification', exc_info=True)

    return jsonify({
        'success': True,
        'action': 'outcome_saved',
        'state': _lesson_studio_state_for_viewer(state, is_teacher=True),
        'status': lesson.status,
        'balance_deducted': bool(lesson.balance_deducted),
    })


@lessons_bp.route('/lesson/<int:lesson_id>/studio/student-notes', methods=['GET', 'POST'])
@login_required
def lesson_studio_student_notes_save(lesson_id: int):
    import hashlib

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    is_teacher = _lesson_studio_is_teacher()
    is_lesson_student = current_user.is_student() and bool(_get_current_lesson_student(lesson))
    if not is_teacher and not is_lesson_student:
        return jsonify({'success': False, 'error': 'Личные заметки доступны только ученику урока'}), 403
    if request.method == 'GET':
        notes = lesson.student_notes or ''
        return jsonify({'success': True, 'notes': notes, 'revision': hashlib.sha256(notes.encode('utf-8')).hexdigest()})
    body = request.get_json(silent=True) or {}
    notes = str(body.get('notes') or '')
    if len(notes) > 20000:
        return jsonify({'success': False, 'error': 'Заметка слишком длинная'}), 400
    lesson = db.session.query(Lesson).filter_by(lesson_id=lesson_id).with_for_update().populate_existing().one()
    current_notes = lesson.student_notes or ''
    current_revision = hashlib.sha256(current_notes.encode('utf-8')).hexdigest()
    if body.get('revision') != current_revision:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Заметка изменилась в другом окне', 'notes': current_notes, 'revision': current_revision}), 409
    lesson.student_notes = notes
    db.session.commit()
    revision = hashlib.sha256(notes.encode('utf-8')).hexdigest()
    from app.lessons.lesson_socket import emit_lesson_student_notes_updated
    emit_lesson_student_notes_updated(lesson.lesson_id, notes, current_user.id, revision)
    return jsonify({'success': True, 'notes': notes, 'revision': revision})


def _theory_os_sections(block: TheoryBlock) -> list[dict]:
    from bs4 import BeautifulSoup
    from app.theory.routes import get_rendered_theory_block_html

    soup = BeautifulSoup(get_rendered_theory_block_html(block.id, block.content or ''), 'html.parser')
    top_sections = soup.find_all('section', recursive=False)
    if len(top_sections) > 1:
        return [{'title': (section.find(['h2', 'h3']) or section).get_text(' ', strip=True)[:160],
                 'html': str(section)} for section in top_sections[:100]]
    headings = soup.find_all(['h2', 'h3'])
    container = headings[0].parent if headings and all(heading.parent is headings[0].parent for heading in headings) else soup
    sections = []
    current = {'title': block.title or 'Материал', 'html': ''}
    for node in list(container.contents):
        if getattr(node, 'name', None) in {'h2', 'h3'} and current['html'].strip():
            sections.append(current)
            current = {'title': node.get_text(' ', strip=True)[:160], 'html': ''}
        current['html'] += str(node)
    if current['html'].strip():
        sections.append(current)
    return sections[:100]


def _theory_os_blocks(section: dict) -> list[dict]:
    from bs4 import BeautifulSoup, Tag

    soup = BeautifulSoup(section['html'], 'html.parser')
    container = soup.section or soup
    blocks = []
    for node in container.children:
        if not isinstance(node, Tag) or node.name in {'h1', 'h2', 'h3'}:
            continue
        label = node.get_text(' ', strip=True)[:100] or node.name
        blocks.append({'index': len(blocks), 'title': label, 'html': str(node)})
    return blocks[:100]


@lessons_bp.route('/lesson/<int:lesson_id>/studio/theory-os', methods=['GET', 'POST'])
@login_required
def lesson_studio_theory_os(lesson_id: int):
    from uuid import uuid4
    from bs4 import BeautifulSoup

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    is_teacher = _lesson_studio_is_teacher()
    course_id = _lesson_studio_course_id(lesson)
    blocks = TheoryBlock.query.filter_by(course_id=course_id).order_by(TheoryBlock.position, TheoryBlock.id).all() if course_id else []
    blocks = [block for block in blocks if (block.content or '').strip() and not (block.content or '').lstrip().startswith('<!--status:draft-->')]
    by_id = {block.id: block for block in blocks}
    if not is_teacher and current_user.is_student() and lesson.student and course_id:
        denied = {row.task_number for row in StudentTheoryAccess.query.filter_by(student_id=lesson.student.student_id, course_id=course_id, can_view=False).all()}
        by_id = {key: block for key, block in by_id.items() if block.task_number not in denied}
    if request.method == 'GET' and request.args.get('preview_block_id'):
        if not is_teacher:
            return jsonify({'success': False, 'error': 'Предпросмотр доступен преподавателю'}), 403
        try:
            preview_id = int(request.args['preview_block_id'])
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Материал не найден'}), 404
        preview_block = by_id.get(preview_id)
        if not preview_block:
            return jsonify({'success': False, 'error': 'Материал не найден'}), 404
        return jsonify({'success': True, 'title': preview_block.title,
                        'sections': _theory_os_sections(preview_block)})
    state = _lesson_studio_state(lesson)
    theory = state.get('theory_os') if isinstance(state.get('theory_os'), dict) else {}
    theory = {**{'fragments': [], 'active_id': None, 'follow': False, 'focus': None, 'presets': []}, **theory}
    if request.method == 'POST':
        if not is_teacher:
            return jsonify({'success': False, 'error': 'Подборкой управляет преподаватель'}), 403
        body = request.get_json(silent=True) or {}
        action = body.get('action')
        fragments = theory['fragments']
        if action in {'add', 'add_article'}:
            try:
                block_id = int(body.get('block_id'))
                section_index = int(body.get('section_index')) if action == 'add' else 0
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'Некорректный раздел'}), 400
            block = by_id.get(block_id)
            sections = _theory_os_sections(block) if block else []
            if not block or section_index < 0 or section_index >= len(sections) or len(fragments) >= 80:
                return jsonify({'success': False, 'error': 'Раздел недоступен'}), 400
            indices = range(len(sections)) if action == 'add_article' else [section_index]
            for index in indices:
                if len(fragments) >= 80:
                    break
                block_index = body.get('block_index') if action == 'add' else None
                if block_index is not None:
                    try:
                        block_index = int(block_index)
                    except (TypeError, ValueError):
                        return jsonify({'success': False, 'error': 'Некорректный блок'}), 400
                    if not 0 <= block_index < len(_theory_os_blocks(sections[index])):
                        return jsonify({'success': False, 'error': 'Блок недоступен'}), 400
                fragments.append({'id': uuid4().hex, 'block_id': block_id, 'section_index': index,
                                  'block_index': block_index, 'revealed': False, 'explanation': '', 'annotation': '', 'highlights': []})
        elif action == 'save_preset':
            name = str(body.get('name') or '').strip()[:100]
            if not name or not fragments or len(theory['presets']) >= 20:
                return jsonify({'success': False, 'error': 'Подборку нельзя сохранить'}), 400
            theory['presets'].append({'id': uuid4().hex, 'name': name,
                                      'fragments': [{key: item.get(key) for key in ('block_id', 'section_index', 'block_index', 'explanation', 'annotation', 'highlights')}
                                                    for item in fragments]})
        elif action == 'load_preset':
            preset = next((item for item in theory['presets'] if item.get('id') == body.get('preset_id')), None)
            if not preset:
                return jsonify({'success': False, 'error': 'Подборка не найдена'}), 404
            theory['fragments'] = [{**item, 'id': uuid4().hex, 'revealed': False} for item in preset['fragments']]
            theory['active_id'] = None
            theory['focus'] = None
        else:
            fragment = next((item for item in fragments if item.get('id') == body.get('fragment_id')), None)
            if not fragment and action not in {'follow', 'clear_focus'}:
                return jsonify({'success': False, 'error': 'Фрагмент не найден'}), 404
            if action == 'remove':
                fragments.remove(fragment)
            elif action == 'move':
                index = fragments.index(fragment)
                if body.get('target_index') is not None:
                    try:
                        target = max(0, min(len(fragments) - 1, int(body['target_index'])))
                    except (TypeError, ValueError):
                        return jsonify({'success': False, 'error': 'Некорректная позиция'}), 400
                else:
                    target = max(0, min(len(fragments) - 1, index + (1 if body.get('direction') == 'down' else -1)))
                fragments.insert(target, fragments.pop(index))
            elif action == 'reveal':
                fragment['revealed'] = bool(body.get('revealed'))
                if fragment['revealed']:
                    theory['active_id'] = fragment['id']
                    theory['focus'] = None
            elif action == 'open':
                theory['active_id'] = fragment['id']
                theory['focus'] = None
            elif action == 'explanation':
                fragment['explanation'] = str(body.get('text') or '')[:5000]
            elif action == 'annotation':
                fragment['annotation'] = str(body.get('text') or '')[:1000]
            elif action == 'focus':
                if not fragment['revealed']:
                    return jsonify({'success': False, 'error': 'Сначала откройте фрагмент ученику'}), 400
                theory['active_id'] = fragment['id']
                theory['focus'] = {'fragment_id': fragment['id'], 'quote': str(body.get('quote') or '')[:500],
                                   'author': str(getattr(current_user, 'username', '') or 'Преподаватель')[:80]}
            elif action == 'highlight':
                quote = str(body.get('quote') or '').strip()[:500]
                if not quote or len(fragment.get('highlights') or []) >= 30:
                    return jsonify({'success': False, 'error': 'Выделение недоступно'}), 400
                block = by_id.get(fragment.get('block_id'))
                sections = _theory_os_sections(block) if block else []
                index = fragment.get('section_index')
                if not isinstance(index, int) or not 0 <= index < len(sections):
                    return jsonify({'success': False, 'error': 'Материал не найден'}), 404
                source = sections[index]
                block_index = fragment.get('block_index')
                if block_index is not None:
                    parts = _theory_os_blocks(source)
                    if not isinstance(block_index, int) or not 0 <= block_index < len(parts):
                        return jsonify({'success': False, 'error': 'Блок не найден'}), 404
                    source = parts[block_index]
                if quote not in (BeautifulSoup(source['html'], 'html.parser').get_text() + str(fragment.get('explanation') or '')):
                    return jsonify({'success': False, 'error': 'Выделенный текст изменился'}), 409
                fragment.setdefault('highlights', []).append({
                    'id': uuid4().hex, 'quote': quote, 'prefix': str(body.get('prefix') or '')[-32:],
                    'suffix': str(body.get('suffix') or '')[:32],
                    'comment': str(body.get('comment') or '')[:1000],
                    'author': str(getattr(current_user, 'username', '') or 'Преподаватель')[:80],
                })
            elif action == 'clear_highlight':
                fragment['highlights'] = [item for item in fragment.get('highlights', []) if item.get('id') != body.get('highlight_id')]
            elif action == 'clear_focus':
                theory['focus'] = None
            elif action == 'follow':
                theory['follow'] = bool(body.get('enabled'))
            else:
                return jsonify({'success': False, 'error': 'Неизвестное действие'}), 400
        state['theory_os'] = theory
        _save_lesson_studio_state(lesson, state)
    library = []
    if is_teacher:
        library = [{'id': block.id, 'title': block.title or f'Тема {block.task_number}',
                    'sections': [{'index': index, 'title': item['title'],
                                  'preview': BeautifulSoup(item['html'], 'html.parser').get_text(' ', strip=True)[:220],
                                  'blocks': [{'index': part['index'], 'title': part['title']} for part in _theory_os_blocks(item)]}
                                 for index, item in enumerate(_theory_os_sections(block))]}
                   for block in blocks]
    visible = []
    for fragment in theory['fragments']:
        if not is_teacher and not fragment.get('revealed'):
            continue
        block = by_id.get(fragment.get('block_id'))
        if not block:
            continue
        sections = _theory_os_sections(block)
        index = fragment.get('section_index')
        if not isinstance(index, int) or not 0 <= index < len(sections):
            continue
        selected = sections[index]
        block_index = fragment.get('block_index')
        if block_index is not None:
            parts = _theory_os_blocks(selected)
            if not isinstance(block_index, int) or not 0 <= block_index < len(parts):
                continue
            selected = {'title': f"{selected['title']} · {parts[block_index]['title']}", 'html': parts[block_index]['html']}
        visible.append({**fragment, 'title': selected['title'], 'html': selected['html'],
                        'source_title': block.title or f'Тема {block.task_number}'})
    return jsonify({'success': True, 'library': library, 'fragments': visible,
                    'active_id': theory.get('active_id'), 'follow': theory.get('follow'), 'focus': theory.get('focus'),
                    'presets': theory['presets'] if is_teacher else []})


@lessons_bp.route('/lesson/<int:lesson_id>/studio/os-code', methods=['GET', 'POST'])
@login_required
def lesson_os_code_save(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    page_id = str(request.args.get('page_id') or (request.get_json(silent=True) or {}).get('page_id') or 'page_1')
    summaries = (lesson.review_summaries or {})
    page_workspaces = summaries.get('_os_page_workspaces') or {}
    stored = page_workspaces.get(page_id)
    if not stored:
        if page_id == 'page_1':
            stored = summaries.get('_os_workspace') or {}
        else:
            stored = {}

    if request.method == 'GET':
        from app.lessons.lesson_socket import _load_cached_code_state
        live_state = _load_cached_code_state(lesson_id, page_id=page_id) or {}
        stored_revision = int(stored.get('revision') or stored.get('version') or 0)
        live_revision = int(live_state.get('revision') or live_state.get('version') or 0)
        if live_state and live_revision >= stored_revision:
            stored = live_state
        files = dict(stored.get('files') or {})
        if not files and stored.get('code') is not None:
            files[stored.get('file_name') or 'main.py'] = stored.get('code') or ''
        if not files:
            files['main.py'] = ''
        active_file = stored.get('active_file') or stored.get('file_name') or 'main.py'
        open_tabs = list(stored.get('open_tabs') or [active_file])
        revision = int(stored.get('revision') or stored.get('version') or 0)
        return jsonify({
            'success': True,
            'page_id': page_id,
            'code': files.get(active_file, stored.get('code') or ''),
            'file_name': active_file,
            'files': files,
            'open_tabs': open_tabs,
            'active_file': active_file,
            'revision': revision,
            'updated_at': stored.get('updated_at')
        })
    is_student = current_user.is_student() and bool(_get_current_lesson_student(lesson))
    if is_student:
        from app.lessons.lesson_socket import _room_control
        ctrl = _room_control(lesson_id)
        is_student = bool(ctrl.get('student_code_editing') and not ctrl.get('freeze_student') and not ctrl.get('is_frozen'))
    if not (_lesson_studio_is_teacher() or is_student):
        abort(403)
    payload = request.get_json(silent=True) or {}
    if not payload and request.data:
        try:
            payload = json.loads(request.data.decode('utf-8'))
        except Exception:
            payload = {}

    page_id = str(payload.get('page_id') or page_id or 'page_1')
    incoming_code = str(payload.get('code') or '').replace('\r\n', '\n').replace('\r', '\n')
    incoming_file = str(payload.get('file_name') or 'main.py')[:120]
    incoming_files = payload.get('files')
    incoming_tabs = payload.get('open_tabs')
    incoming_active = str(payload.get('active_file') or incoming_file)[:120]
    base_revision = payload.get('base_revision')

    files_dict: dict[str, str] = {}
    if isinstance(incoming_files, dict) and incoming_files:
        total_len = 0
        for k, v in incoming_files.items():
            clean_name = str(k)[:120].replace('/', '').replace('\\', '').replace('\0', '').strip()
            clean_val = str(v)[:100000].replace('\r\n', '\n').replace('\r', '\n')
            total_len += len(clean_val)
            if clean_name:
                files_dict[clean_name] = clean_val
        if total_len > 500_000:
            return jsonify({'success': False, 'error': 'Суммарный размер файлов превышает 500 КБ'}), 400
    else:
        if len(incoming_code) > 100_000:
            return jsonify({'success': False, 'error': 'Код слишком длинный'}), 400
        clean_file = incoming_file.replace('/', '').replace('\\', '').replace('\0', '').strip() or 'main.py'
        files_dict[clean_file] = incoming_code

    if not files_dict:
        files_dict['main.py'] = ''

    if isinstance(incoming_tabs, list) and incoming_tabs:
        open_tabs = [str(t)[:120] for t in incoming_tabs if str(t)[:120] in files_dict]
    else:
        open_tabs = [incoming_active if incoming_active in files_dict else list(files_dict.keys())[0]]

    if not open_tabs:
        open_tabs = list(files_dict.keys())[:1]

    if incoming_active not in files_dict:
        incoming_active = open_tabs[0]

    from app.lessons.lesson_socket import (
        _lock_and_get_lesson,
        _lesson_operation_locks,
        _get_code_state_cache,
        _set_code_state_cache,
        emit_lesson_code_persisted,
    )
    from threading import RLock

    operation_lock = _lesson_operation_locks.setdefault(lesson_id, RLock())
    with operation_lock:
        target_lesson = _lock_and_get_lesson(lesson_id) or lesson
        summaries = dict(target_lesson.review_summaries or {})
        page_workspaces = dict(summaries.get('_os_page_workspaces') or {})
        stored = page_workspaces.get(page_id)
        if not stored:
            if page_id == 'page_1':
                stored = summaries.get('_os_workspace') or {}
            else:
                stored = {}

        current_rev = int(stored.get('revision') or stored.get('version') or 0)
        in_mem_state = _get_code_state_cache(lesson_id, page_id) or {}
        mem_rev = int(in_mem_state.get('revision') or in_mem_state.get('version') or 0)
        current_rev = max(current_rev, mem_rev)

        deleted_files = list(in_mem_state.get('deleted_files') or stored.get('deleted_files') or [])
        for df in deleted_files:
            files_dict.pop(df, None)
            if df in open_tabs:
                open_tabs.remove(df)
        if not files_dict:
            files_dict['main.py'] = ''
        if not open_tabs:
            open_tabs = ['main.py']
        if incoming_active not in files_dict:
            incoming_active = open_tabs[0]

        force = bool(payload.get('force')) and _lesson_studio_is_teacher()
        if not force:
            if base_revision is not None:
                try:
                    base_rev_int = int(base_revision)
                    if base_rev_int < current_rev:
                        current_files = dict(in_mem_state.get('files') or stored.get('files') or {})
                        if not current_files and (stored.get('code') is not None):
                            current_files[stored.get('file_name') or 'main.py'] = stored.get('code') or ''
                        if files_dict != current_files:
                            return jsonify({
                                'success': False,
                                'conflict': True,
                                'current_revision': current_rev,
                                'rejected_base_revision': base_rev_int,
                                'file_name': incoming_active,
                                'error': 'Конфликт версий: на сервере уже есть более новая редакция файла.'
                            }), 409
                    else:
                        current_rev = max(current_rev, base_rev_int)
                except (ValueError, TypeError):
                    pass
            elif current_rev > 0:
                current_files = dict(in_mem_state.get('files') or stored.get('files') or {})
                if not current_files and (stored.get('code') is not None):
                    current_files[stored.get('file_name') or 'main.py'] = stored.get('code') or ''
                if files_dict != current_files:
                    return jsonify({
                        'success': False,
                        'conflict': True,
                        'current_revision': current_rev,
                        'rejected_base_revision': 0,
                        'file_name': incoming_active,
                        'error': 'Конфликт версий: на сервере уже есть более новая редакция файла.'
                    }), 409

        from time import time
        new_rev = current_rev + 1
        updated_at_ms = int(time() * 1000)

        workspace_data = {
            'files': files_dict,
            'deleted_files': deleted_files,
            'open_tabs': open_tabs,
            'active_file': incoming_active,
            'code': files_dict.get(incoming_active, ''),
            'file_name': incoming_active,
            'revision': new_rev,
            'version': new_rev,
            'page_id': page_id,
            'updated_at': updated_at_ms,
            'last_modified_by': current_user.id
        }
        page_workspaces[page_id] = workspace_data
        summaries['_os_page_workspaces'] = page_workspaces
        if page_id == 'page_1':
            summaries['_os_workspace'] = workspace_data
        target_lesson.review_summaries = summaries
        flag_modified(target_lesson, 'review_summaries')
        db.session.commit()

        _set_code_state_cache(lesson_id, workspace_data, page_id=page_id)
        from app.runtime_state import set_json
        from app.lessons.lesson_socket import _code_state_key, LESSON_CACHE_TTL
        set_json(_code_state_key(lesson_id, page_id=page_id), workspace_data, ttl_seconds=LESSON_CACHE_TTL)
        if page_id == 'page_1':
            set_json(_code_state_key(lesson_id), workspace_data, ttl_seconds=LESSON_CACHE_TTL)

        emit_lesson_code_persisted(lesson_id, {
            "lesson_id": lesson_id,
            "page_id": page_id,
            "file_name": incoming_active,
            "revision": new_rev,
            "updated_at": updated_at_ms,
            "status": "saved",
            "durable": True,
        })

        return jsonify({
            'success': True,
            'page_id': page_id,
            'revision': new_rev,
            'status': 'saved',
            'durable': True,
            'files_count': len(files_dict)
        })


@lessons_bp.route('/lesson/<int:lesson_id>/status', methods=['GET'])
@login_required
def lesson_status_get(lesson_id: int):
    """Возвращает текущий статус урока (для поллинга в комнате ожидания и UI)."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    student = lesson.student
    can_access = can_user_access_student(
        current_user,
        student_user_id=getattr(student, 'user_id', None),
        student_platform_id=getattr(student, 'platform_id', None),
    )
    if not can_access and current_user.is_student():
        try:
            can_access = int(current_user.id) == int(getattr(student, 'user_id', None) or getattr(student, 'student_id', None))
        except Exception:
            can_access = False
    if not can_access and not (current_user.is_admin() or current_user.is_creator() or _lesson_studio_is_teacher()):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    return jsonify({
        'success': True,
        'lesson_id': lesson.lesson_id,
        'status': lesson.status,
        'is_live': lesson.status == 'in_progress',
        'is_completed': lesson.status == 'completed',
        'started_at': lesson.started_at.isoformat() if lesson.started_at else None,
    })


@lessons_bp.route('/lessons/room/<int:lesson_id>')
@login_required
def lessons_room_redirect(lesson_id: int):
    """Совместимый маршрут: редирект с plural /lessons/room на каноничный /lesson/<id>/room."""
    return redirect(url_for('lessons.lesson_interactive_room', lesson_id=lesson_id, **request.args))


@lessons_bp.route('/lesson/<int:lesson_id>/room')
@login_required
def lesson_interactive_room(lesson_id: int):
    """Интерактивная комната урока (Bento Studio Room)"""
    lesson = Lesson.query.options(
        db.joinedload(Lesson.student),
        db.joinedload(Lesson.homework_tasks).joinedload(LessonTask.task),
    ).get_or_404(lesson_id)

    student = lesson.student
    can_access = can_user_access_student(
        current_user,
        student_user_id=getattr(student, 'user_id', None),
        student_platform_id=getattr(student, 'platform_id', None),
    )
    if not can_access and current_user.is_student():
        try:
            can_access = int(current_user.id) == int(getattr(student, 'user_id', None) or getattr(student, 'student_id', None))
        except Exception:
            can_access = False
    if not can_access and not (current_user.is_admin() or current_user.is_creator()):
        from flask import abort
        abort(403)

    is_studio_teacher = _lesson_studio_is_teacher()

    from app.lessons.lesson_socket import is_user_banned_from_lesson
    if not is_studio_teacher and current_user.is_authenticated and is_user_banned_from_lesson(lesson.lesson_id, current_user.id):
        flash('Доступ к уроку временно ограничен преподавателем.', 'warning')
        return redirect('/schedule')

    # Если заходит ученик (не преподаватель), и урок ещё только "запланирован" —
    # отправляем в комнату ожидания: ученик не может зайти на урок, пока преподаватель его не начнет.
    # The guided product tour must show the real Studio layout, not a dead-end
    # waiting room. This flag is emitted only by the local demo dashboard.
    demo_preview = request.args.get('demo_preview') == '1'
    if not demo_preview and not is_studio_teacher and current_user.is_student() and lesson.status == 'planned':
        tutor_user = User.query.get(student.tutor_id) if (student and getattr(student, 'tutor_id', None)) else None
        teacher_name = tutor_user.username if tutor_user else 'Преподаватель КЕГЭ'
        return render_template(
            'sandbox/lesson_waiting_room.html',
            lesson=lesson,
            student=student,
            teacher_name=teacher_name,
            active_page='lesson_room'
        )

    classwork_tasks = get_sorted_assignments(lesson, 'classwork')
    if not is_studio_teacher:
        classwork_tasks = [
            item for item in classwork_tasks
            if bool(getattr(item, 'is_visible_to_student', True))
        ]
    studio_state = _lesson_studio_state_for_viewer(_lesson_studio_state(lesson), is_teacher=is_studio_teacher)
    tasks_json = json.dumps([
        {
            'lesson_task_id': t.lesson_task_id,
            'task_id': t.task_id,
            'assignment_type': t.assignment_type,
            'title': _task_display_title(
                t.task,
                f'Задание №{t.task.task_number} (№{idx + 1})' if t.task and t.task.task_number else f'Задание #{idx + 1}',
            ),
            'description': _task_room_description(t.task) if t.task else 'Условие задачи...',
            'answer': (t.student_answer or (t.task.answer if t.task else '')) if (is_studio_teacher or bool(getattr(t, 'is_answer_visible_to_student', False))) else '',
            'answer_visible_to_student': bool(getattr(t, 'is_answer_visible_to_student', False)),
            'student_submission': t.student_submission or '',
            'starter_code': (t.task.starter_code if t.task and t.task.starter_code else '') or '',
            'hints': (t.task.hints if t.task and t.task.hints else []) or [],
            'teacher_comment': t.teacher_comment or '',
            'submission_correct': t.submission_correct,
            'status': t.status or 'pending',
            'visible_to_student': bool(getattr(t, 'is_visible_to_student', True)),
            'submission_enabled': _is_task_submit_enabled(lesson, 'classwork'),
            'attempts_used': len(t.attempts or []),
            'max_attempts': max(1, int(t.get_effective_max_attempts() or 1)),
            'can_submit': bool(
                current_user.is_student()
                and _is_task_submit_enabled(lesson, 'classwork')
                and _is_task_editable_for_student(lesson, classwork_tasks, t)
            ),
            'order': idx + 1
        } for idx, t in enumerate(classwork_tasks or [])
    ], ensure_ascii=False) if classwork_tasks else '[]'

    summary_text = lesson.notes or ''
    video_url = getattr(lesson, 'video_url', None) or ''
    timecodes = getattr(lesson, 'timecodes', None) or []

    tutor_user = User.query.get(student.tutor_id) if (student and getattr(student, 'tutor_id', None)) else None
    teacher_name = tutor_user.username if tutor_user else (current_user.username if current_user else 'Преподаватель КЕГЭ')
    teacher_avatar = f"https://api.dicebear.com/7.x/avataaars/svg?seed={teacher_name}&backgroundColor=fef3c7"
    is_live = (lesson.status == 'in_progress')
    try:
        can_open_task_generator = bool(
            is_studio_teacher and (
                current_user.is_admin()
                or current_user.is_creator()
                or has_permission(current_user, 'task.manage')
            )
        )
    except Exception:
        can_open_task_generator = False
    # У урока курс хранится в exam_course_id. Не берём course_id из URL или
    # клиентского состояния: это исключает открытие чужого материала.
    lesson_course_id = _lesson_studio_course_id(lesson)
    theory_blocks = (
        TheoryBlock.query.filter_by(course_id=lesson_course_id)
        .order_by(TheoryBlock.position, TheoryBlock.id)
        .all()
        if lesson_course_id else []
    )
    denied_theory_numbers = set()
    if not is_studio_teacher and current_user.is_student() and student and lesson_course_id:
        denied_theory_numbers = {
            row.task_number for row in StudentTheoryAccess.query.filter_by(
                student_id=student.student_id,
                course_id=lesson_course_id,
                can_view=False,
            ).all()
        }
    # Lightweight metadata only: trainer.html loads full theory HTML lazily via API
    # with Redis caching (get_rendered_theory_block_html). Avoid rendering all 35
    # theory blocks synchronously on every room open (~17s CPU / ~10MB HTML).
    theory_items = [
        {
            'id': item.id,
            'title': item.title or f'Тема {item.task_number}',
            'task_number': item.task_number,
            'url': url_for('theory.theory_view_block', block_id=item.id, course_id=lesson_course_id),
        }
        for item in theory_blocks
        if item.task_number not in denied_theory_numbers
        and (item.content or '').strip()
        and not (item.content or '').lstrip().startswith('<!--status:draft-->')
    ]
    if not is_studio_teacher:
        theory_items = []
    room_materials = lesson.materials or []
    if isinstance(room_materials, str):
        try:
            room_materials = json.loads(room_materials)
        except (TypeError, ValueError):
            room_materials = []
    if not isinstance(room_materials, list):
        room_materials = []

    from app.ai_lab.course_adapter import synthetic_lesson_task_binding_options
    synthetic_course_task_binding_options = synthetic_lesson_task_binding_options(
        lesson.lesson_id, int(current_user.id)
    )

    linked_homework_url = None
    lesson_homework_list = []
    if is_studio_teacher:
        seen_assignment_ids = set()
        candidate_assignments = []
        asgn_load_opts = (db.selectinload(Assignment.tasks).joinedload(AssignmentTask.task),)
        for a in (
            Assignment.query.options(*asgn_load_opts)
            .filter_by(lesson_id=lesson.lesson_id, is_active=True)
            .order_by(Assignment.assignment_id.desc())
            .all()
        ):
            if a.assignment_id not in seen_assignment_ids:
                seen_assignment_ids.add(a.assignment_id)
                candidate_assignments.append(a)
        if lesson.student_id:
            for a in (
                Assignment.query.options(*asgn_load_opts)
                .join(Submission, Submission.assignment_id == Assignment.assignment_id)
                .filter(Submission.student_id == lesson.student_id, Assignment.is_active == True)
                .order_by(Assignment.assignment_id.desc())
                .limit(10)
                .all()
            ):
                if a.assignment_id not in seen_assignment_ids:
                    seen_assignment_ids.add(a.assignment_id)
                    candidate_assignments.append(a)

        subs_by_assignment_id = {}
        if candidate_assignments and lesson.student_id:
            candidate_ids = [a.assignment_id for a in candidate_assignments]
            for s in (
                Submission.query.options(db.selectinload(Submission.answers))
                .filter(
                    Submission.assignment_id.in_(candidate_ids),
                    Submission.student_id == lesson.student_id,
                )
                .all()
            ):
                subs_by_assignment_id.setdefault(s.assignment_id, s)

        for asgn in candidate_assignments:
            sub = subs_by_assignment_id.get(asgn.assignment_id)
            ans_map = {ans.assignment_task_id: ans for ans in sub.answers} if sub and sub.answers else {}
            task_items = []
            for at in sorted(asgn.tasks or [], key=lambda item: (item.order_index, item.assignment_task_id)):
                ans = ans_map.get(at.assignment_task_id)
                task_title = _task_display_title(at.task, f'Задание №{at.order_index + 1}') if at.task else f'Задание №{at.order_index + 1}'
                task_items.append({
                    'assignment_task_id': at.assignment_task_id,
                    'task_id': at.task_id,
                    'task_number': getattr(at.task, 'task_number', None) if at.task else None,
                    'title': task_title,
                    'max_score': at.max_score or (ans.max_score if ans else 1),
                    'score': ans.score if ans else None,
                    'is_correct': ans.is_correct if ans else None,
                    'needs_revision': bool(ans.needs_revision) if ans else False,
                    'reviewed': bool(ans.reviewed_at) if ans else False,
                    'has_student_code': bool(ans and ans.student_code),
                    'student_code': ans.student_code if ans else '',
                    'student_answer': ans.value if ans else '',
                    'content_html': _task_room_description(at.task) if at.task else '',
                    'workspace_url': url_for('task_workspace.workspace_page', context_type='submission_task', context_id=sub.submission_id, assignment_task_id=at.assignment_task_id) if sub else None,
                })
            first_ws_url = next((t['workspace_url'] for t in task_items if t['workspace_url']), None)
            lesson_homework_list.append({
                'assignment_id': asgn.assignment_id,
                'title': asgn.title,
                'assignment_type': asgn.assignment_type,
                'is_lesson_linked': bool(asgn.lesson_id == lesson.lesson_id),
                'deadline': asgn.deadline.isoformat() if asgn.deadline else None,
                'submission_id': sub.submission_id if sub else None,
                'status': (sub.status if sub else 'NOT_STARTED'),
                'total_score': sub.total_score if sub else None,
                'max_score': sub.max_score if sub else None,
                'percentage': sub.percentage if sub else None,
                'is_published': bool(sub and sub.results_published_at),
                'first_workspace_url': first_ws_url,
                'full_review_url': (
                    url_for('assignments.submission_grade_view', submission_id=sub.submission_id)
                    if (sub and sub.submission_id)
                    else url_for('assignments.assignment_view', assignment_id=asgn.assignment_id)
                ),
                'tasks': task_items,
            })
            if not linked_homework_url and first_ws_url:
                linked_homework_url = first_ws_url
    else:
        linked_assignments = Assignment.query.filter_by(lesson_id=lesson.lesson_id, assignment_type='homework', is_active=True).order_by(Assignment.assignment_id.desc()).all()
        for linked_assignment in linked_assignments:
            linked_submission = Submission.query.filter_by(assignment_id=linked_assignment.assignment_id, student_id=lesson.student_id).first()
            linked_task = min(linked_assignment.tasks, key=lambda item: (item.order_index, item.assignment_task_id)) if linked_assignment.tasks else None
            if linked_submission and linked_task:
                linked_homework_url = url_for('task_workspace.workspace_page', context_type='submission_task', context_id=linked_submission.submission_id, assignment_task_id=linked_task.assignment_task_id)
                break

    from app.lessons.lesson_socket import _load_cached_board_active_page, _load_cached_code_state
    room_initial_page_id = _load_cached_board_active_page(lesson.lesson_id) or 'page_1'
    room_initial_workspace = _load_cached_code_state(lesson.lesson_id, page_id=room_initial_page_id) or {}

    previous_lesson_summary = None
    if is_studio_teacher:
        try:
            from app.schedule.previous_lesson_summary import get_previous_lesson_summary
            tz_name = effective_timezone_name(current_user)
            previous_lesson_summary = get_previous_lesson_summary(lesson, tz_name=tz_name)
        except Exception:
            logger.warning('Could not load previous_lesson_summary for lesson %s', lesson.lesson_id, exc_info=True)

    return render_template(
        'sandbox/trainer.html',
        lesson=lesson,
        lesson_id=lesson.lesson_id,
        student=student,
        classwork_tasks=classwork_tasks,
        synthetic_course_task_binding_options=synthetic_course_task_binding_options,
        tasks_json=tasks_json,
        summary_text=summary_text,
        previous_lesson_summary=previous_lesson_summary,
        video_url=video_url,
        timecodes=timecodes,
        teacher_name=teacher_name,
        teacher_avatar=teacher_avatar,
        is_live=is_live,
        studio_state=studio_state,
        is_studio_teacher=is_studio_teacher,
        can_open_task_generator=can_open_task_generator,
        theory_items=theory_items,
        room_materials=room_materials,
        sandbox_initial_page_id=room_initial_page_id,
        room_os_workspace=room_initial_workspace,
        room_os_code=room_initial_workspace.get('code') or '',
        linked_homework_url=linked_homework_url,
        lesson_homework=lesson_homework_list,
        is_demo_preview=demo_preview,
        room_mode=True,
        room_student_notes=lesson.student_notes or '',
        livekit_enabled=LiveKitService.is_enabled_for_user(current_user, lesson),
        trainer_token=None,
        config_error=None,
        zen_mode=False,
        passthrough={},
        task_numbers=[],
        active_page='lesson_room'
    )


def _whiteboard_access(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    student = lesson.student
    if not student:
        abort(403)
    if current_user.is_student():
        if not _get_current_lesson_student(lesson):
            abort(403)
        role = 'student'
    elif current_user.is_parent():
        if not can_user_access_student(current_user, student_user_id=student.user_id):
            abort(403)
        role = 'parent'
    else:
        scope = get_user_scope(current_user)
        if not scope.get('can_see_all'):
            from app.schedule.ownership_service import can_user_view_lesson
            allowed, _reason = can_user_view_lesson(current_user, lesson)
            if not allowed:
                abort(403)
        role = 'teacher'
    return lesson, role


def _whiteboard_export_document(document: dict, scope: str, page_id: str | None, frame_id: str | None) -> dict:
    """Выбирает переносимый срез доски, не включая состояние проведения."""
    portable = boostudy_export(document)["document"]
    if scope == 'all':
        return portable
    pages = portable.get('pages') or []
    page = next((item for item in pages if item.get('id') == page_id), None) if page_id else next((item for item in pages if item.get('id') == portable.get('active_page_id')), None)
    if not page:
        raise WhiteboardOperationError('Страница для экспорта не найдена')
    if scope != 'frame':
        portable['pages'] = [page]
        portable['active_page_id'] = page['id']
        return portable
    frame = next((item for item in page.get('objects', []) if item.get('id') == frame_id and item.get('type') == 'frame'), None)
    if not frame:
        raise WhiteboardOperationError('Фрейм для экспорта не найден')
    selected_ids = {frame['id']}
    selected_ids.update(item['id'] for item in page.get('objects', []) if (item.get('data') or {}).get('frame_id') == frame['id'])
    page = {**page, 'objects': [item for item in page.get('objects', []) if item.get('id') in selected_ids]}
    portable['pages'] = [page]
    portable['active_page_id'] = page['id']
    return portable


def _lesson_asset_path(lesson_id: int, asset_url: str | None) -> str | None:
    if not asset_url:
        return None
    filename = os.path.basename(urlparse(str(asset_url)).path)
    if not filename or filename in {'.', '..'}:
        return None
    root = os.path.abspath(_lesson_material_root(lesson_id))
    path = os.path.abspath(os.path.join(root, filename))
    if os.path.commonpath([root, path]) != root or not os.path.isfile(path):
        return None
    return path


def _embed_board_assets(lesson_id: int, document: dict) -> None:
    """Встраивает локальные assets в portable-копию, чтобы файл был самодостаточным."""
    for page in document.get('pages', []):
        for item in page.get('objects', []):
            data = item.get('data') if isinstance(item.get('data'), dict) else {}
            if item.get('type') not in {'image', 'file'} or data.get('data_url'):
                continue
            path = _lesson_asset_path(lesson_id, data.get('url'))
            if not path:
                continue
            try:
                with open(path, 'rb') as source:
                    raw = source.read()
                mime = data.get('mime_type') or mimetypes.guess_type(path)[0] or 'application/octet-stream'
                data['data_url'] = f'data:{mime};base64,{base64.b64encode(raw).decode("ascii")}'
                item['data'] = data
            except OSError:
                continue


def _svg_escape(value: object) -> str:
    return html_escape(str(value or ''), quote=True)


def _whiteboard_svg(document: dict) -> str:
    pages = document.get('pages') or []
    page = pages[0] if pages else {'title': 'Холст', 'objects': []}
    objects = page.get('objects') or []
    if objects:
        bounds = []
        for item in objects:
            x, y = float(item.get('x') or 0), float(item.get('y') or 0)
            width, height = max(1, float(item.get('width') or 1)), max(1, float(item.get('height') or 1))
            bounds.append((x, y, width, height))
        left = min(value[0] for value in bounds) - 48
        top = min(value[1] for value in bounds) - 48
        right = max(value[0] + value[2] for value in bounds) + 48
        bottom = max(value[1] + value[3] for value in bounds) + 48
    else:
        left, top, right, bottom = 0, 0, 1200, 800
    width, height = max(120, right - left), max(80, bottom - top)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width:g}" height="{height:g}" viewBox="{left:g} {top:g} {width:g} {height:g}">', '<rect width="100%" height="100%" fill="#ffffff"/>']
    for item in objects:
        data = item.get('data') if isinstance(item.get('data'), dict) else {}
        x, y = float(item.get('x') or 0), float(item.get('y') or 0)
        item_width, item_height = max(1, float(item.get('width') or 1)), max(1, float(item.get('height') or 1))
        rotation = float(item.get('rotation') or 0)
        transform = f' transform="rotate({rotation:g} {x + item_width / 2:g} {y + item_height / 2:g})"' if rotation else ''
        object_type = item.get('type')
        if object_type == 'shape':
            fill, stroke = '#eef2ff', '#4f46e5'
            shape = data.get('shape')
            if shape == 'ellipse':
                parts.append(f'<ellipse cx="{x + item_width / 2:g}" cy="{y + item_height / 2:g}" rx="{item_width / 2:g}" ry="{item_height / 2:g}" fill="{fill}" stroke="{stroke}" stroke-width="3"{transform}/>')
            elif shape == 'diamond':
                points = f'{x + item_width / 2:g},{y:g} {x + item_width:g},{y + item_height / 2:g} {x + item_width / 2:g},{y + item_height:g} {x:g},{y + item_height / 2:g}'
                parts.append(f'<polygon points="{points}" fill="{fill}" stroke="{stroke}" stroke-width="3"{transform}/>')
            elif shape == 'triangle':
                points = f'{x + item_width / 2:g},{y:g} {x + item_width:g},{y + item_height:g} {x:g},{y + item_height:g}'
                parts.append(f'<polygon points="{points}" fill="{fill}" stroke="{stroke}" stroke-width="3"{transform}/>')
            else:
                radius = 14 if shape == 'rounded' else 5
                parts.append(f'<rect x="{x:g}" y="{y:g}" width="{item_width:g}" height="{item_height:g}" rx="{radius}" fill="{fill}" stroke="{stroke}" stroke-width="3"{transform}/>')
        elif object_type == 'arrow':
            start, end = data.get('start') or {'x': 0, 'y': item_height / 2}, data.get('end') or {'x': item_width, 'y': item_height / 2}
            sx, sy, ex, ey = float(start.get('x') or 0) + x, float(start.get('y') or 0) + y, float(end.get('x') or item_width) + x, float(end.get('y') or item_height / 2) + y
            angle = math.atan2(ey - sy, ex - sx)
            head = 10
            left_point = (ex - head * math.cos(angle - math.pi / 6), ey - head * math.sin(angle - math.pi / 6))
            right_point = (ex - head * math.cos(angle + math.pi / 6), ey - head * math.sin(angle + math.pi / 6))
            parts.append(f'<line x1="{sx:g}" y1="{sy:g}" x2="{ex:g}" y2="{ey:g}" stroke="#4f46e5" stroke-width="3" stroke-linecap="round"{transform}/>')
            parts.append(f'<polygon points="{ex:g},{ey:g} {left_point[0]:g},{left_point[1]:g} {right_point[0]:g},{right_point[1]:g}" fill="#4f46e5"{transform}/>')
        elif object_type == 'stroke':
            points = ' '.join(f'{float(point.get("x") or 0):g},{float(point.get("y") or 0):g}' for point in (data.get('points') or []) if isinstance(point, dict))
            if points:
                parts.append(f'<polyline points="{_svg_escape(points)}" fill="none" stroke="{_svg_escape(data.get("color") or "#4f46e5")}" stroke-width="{float(data.get("size") or 4):g}" stroke-linecap="round" stroke-linejoin="round" opacity="{float(data.get("opacity") or 1):g}"/>')
        elif object_type in {'text', 'sticky', 'comment'}:
            fill = '#fff7cc' if object_type == 'sticky' else '#eff6ff' if object_type == 'comment' else 'transparent'
            if fill != 'transparent':
                parts.append(f'<rect x="{x:g}" y="{y:g}" width="{item_width:g}" height="{item_height:g}" rx="10" fill="{fill}" stroke="#cbd5e1"{transform}/>')
            text = _svg_escape(data.get('text') or data.get('label') or '')
            parts.append(f'<text x="{x + 12:g}" y="{y + 24:g}" fill="#1e293b" font-family="Arial, sans-serif" font-size="14"{transform}>{text}</text>')
        elif object_type == 'frame':
            parts.append(f'<rect x="{x:g}" y="{y:g}" width="{item_width:g}" height="{item_height:g}" rx="14" fill="#eef2ff" fill-opacity=".35" stroke="{_svg_escape(data.get("color") or "#818cf8")}" stroke-width="2" stroke-dasharray="8 6"{transform}/>')
            parts.append(f'<text x="{x + 16:g}" y="{y + 26:g}" fill="#4338ca" font-family="Arial, sans-serif" font-size="16" font-weight="700"{transform}>{_svg_escape(data.get("label") or "Фрейм")}</text>')
        elif object_type in {'image', 'file'}:
            label = _svg_escape(data.get('name') or 'Материал')
            parts.append(f'<rect x="{x:g}" y="{y:g}" width="{item_width:g}" height="{item_height:g}" rx="10" fill="#f8fafc" stroke="#94a3b8"{transform}/><text x="{x + 12:g}" y="{y + 24:g}" fill="#334155" font-family="Arial, sans-serif" font-size="14"{transform}>{label}</text>')
    parts.append('</svg>')
    return ''.join(parts)


def _whiteboard_pdf(lesson_id: int, document: dict) -> bytes:
    try:
        from reportlab.lib.colors import HexColor, white
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen import canvas
        from reportlab.lib.utils import ImageReader
    except ImportError as error:
        raise RuntimeError('Для PDF-экспорта не установлен компонент reportlab') from error

    font_name = 'Helvetica'
    for candidate in (
        os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts', 'arial.ttf'),
        '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
        '/usr/share/fonts/TTF/DejaVuSans.ttf',
    ):
        if os.path.isfile(candidate):
            try:
                pdfmetrics.registerFont(TTFont('BooStudySans', candidate))
                font_name = 'BooStudySans'
                break
            except Exception:
                continue

    page_width, page_height = landscape(A4)
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(page_width, page_height), pageCompression=1)
    for page in document.get('pages') or []:
        objects = page.get('objects') or []
        raw_bounds = [(float(item.get('x') or 0), float(item.get('y') or 0), max(1, float(item.get('width') or 1)), max(1, float(item.get('height') or 1))) for item in objects]
        if raw_bounds:
            left = min(item[0] for item in raw_bounds) - 32
            top = min(item[1] for item in raw_bounds) - 32
            right = max(item[0] + item[2] for item in raw_bounds) + 32
            bottom = max(item[1] + item[3] for item in raw_bounds) + 32
        else:
            left, top, right, bottom = 0, 0, 1200, 800
        scale = min((page_width - 72) / max(1, right - left), (page_height - 86) / max(1, bottom - top))
        origin_x, origin_y = 36 - left * scale, page_height - 48 + top * scale

        def tx(value: float) -> float:
            return origin_x + value * scale

        def ty(value: float) -> float:
            return origin_y - value * scale

        pdf.setFillColor(HexColor('#0f172a'))
        pdf.setFont(font_name, 16)
        pdf.drawString(36, page_height - 28, str(page.get('title') or 'Памятка')[:120])
        for item in objects:
            data = item.get('data') if isinstance(item.get('data'), dict) else {}
            x, y = float(item.get('x') or 0), float(item.get('y') or 0)
            width, height = max(1, float(item.get('width') or 1)), max(1, float(item.get('height') or 1))
            object_type = item.get('type')
            if object_type == 'shape':
                pdf.setStrokeColor(HexColor('#4f46e5'))
                pdf.setFillColor(HexColor('#eef2ff'))
                if data.get('shape') == 'ellipse':
                    pdf.ellipse(tx(x), ty(y + height), width * scale, height * scale, stroke=1, fill=1)
                else:
                    pdf.roundRect(tx(x), ty(y + height), width * scale, height * scale, 8 * scale if data.get('shape') == 'rounded' else 2 * scale, stroke=1, fill=1)
            elif object_type == 'arrow':
                start, end = data.get('start') or {'x': 0, 'y': height / 2}, data.get('end') or {'x': width, 'y': height / 2}
                sx, sy, ex, ey = tx(x + float(start.get('x') or 0)), ty(y + float(start.get('y') or height / 2)), tx(x + float(end.get('x') or width)), ty(y + float(end.get('y') or height / 2))
                pdf.setStrokeColor(HexColor('#4f46e5'))
                pdf.setLineWidth(2)
                pdf.line(sx, sy, ex, ey)
                angle = math.atan2(ey - sy, ex - sx)
                head = 8
                pdf.setFillColor(HexColor('#4f46e5'))
                pdf.wedge(ex - head, ey - head, ex + head, ey + head, math.degrees(angle) - 25, 50, stroke=0, fill=1)
            elif object_type == 'stroke':
                points = [point for point in data.get('points') or [] if isinstance(point, dict)]
                if len(points) > 1:
                    pdf.setStrokeColor(HexColor(str(data.get('color') or '#4f46e5')))
                    pdf.setLineWidth(max(.5, float(data.get('size') or 4) * scale))
                    path = pdf.beginPath()
                    path.moveTo(tx(float(points[0].get('x') or 0)), ty(float(points[0].get('y') or 0)))
                    for point in points[1:]:
                        path.lineTo(tx(float(point.get('x') or 0)), ty(float(point.get('y') or 0)))
                    pdf.drawPath(path, stroke=1, fill=0)
            elif object_type in {'text', 'sticky', 'comment'}:
                if object_type == 'sticky':
                    pdf.setFillColor(HexColor('#fff7cc'))
                    pdf.setStrokeColor(HexColor('#eab308'))
                    pdf.roundRect(tx(x), ty(y + height), width * scale, height * scale, 7, stroke=1, fill=1)
                elif object_type == 'comment':
                    pdf.setFillColor(HexColor('#eff6ff'))
                    pdf.setStrokeColor(HexColor('#93c5fd'))
                    pdf.roundRect(tx(x), ty(y + height), width * scale, height * scale, 7, stroke=1, fill=1)
                pdf.setFillColor(HexColor('#1e293b'))
                pdf.setFont(font_name, max(7, min(15, 11 * scale)))
                text = str(data.get('text') or data.get('label') or '')
                for line_index, line in enumerate(textwrap.wrap(text, width=max(12, int(width / 8)))[:12]):
                    pdf.drawString(tx(x + 10), ty(y + 22 + line_index * 16), line)
            elif object_type == 'frame':
                pdf.setFillColor(HexColor('#4338ca'))
                pdf.setStrokeColor(HexColor(str(data.get('color') or '#818cf8')))
                pdf.setDash(6, 4)
                pdf.rect(tx(x), ty(y + height), width * scale, height * scale, stroke=1, fill=0)
                pdf.setDash()
                pdf.setFont(font_name, 12)
                pdf.drawString(tx(x + 10), ty(y + 22), str(data.get('label') or 'Фрейм')[:80])
            elif object_type in {'image', 'file'}:
                asset_path = _lesson_asset_path(lesson_id, data.get('url'))
                rendered = False
                if object_type == 'image' and asset_path:
                    try:
                        pdf.drawImage(ImageReader(asset_path), tx(x), ty(y + height), width * scale, height * scale, preserveAspectRatio=True, anchor='c', mask='auto')
                        rendered = True
                    except Exception:
                        rendered = False
                if not rendered:
                    pdf.setFillColor(HexColor('#f8fafc'))
                    pdf.setStrokeColor(HexColor('#94a3b8'))
                    pdf.roundRect(tx(x), ty(y + height), width * scale, height * scale, 7, stroke=1, fill=1)
                    pdf.setFillColor(HexColor('#334155'))
                    pdf.setFont(font_name, 10)
                    pdf.drawString(tx(x + 10), ty(y + 24), str(data.get('name') or 'Материал')[:70])
        pdf.showPage()
    pdf.save()
    return output.getvalue()


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard', methods=['GET'])
@login_required
def lesson_whiteboard_get(lesson_id: int):
    """Возвращает внутренний документ доски урока и права текущего участника."""
    _lesson, role = _whiteboard_access(lesson_id)
    bootstrap_mode = request.args.get('bootstrap') == '1'
    if bootstrap_mode:
        try:
            from datetime import datetime as _dt, timezone as _tz
            from app.lessons.lesson_socket import (
                _current_board_revision,
                _load_cached_board_data,
                _room_control,
            )
            cached_strokes, cached_pages, cached_active_page = _load_cached_board_data(lesson_id)
            if cached_pages:
                def _compact_overlay_stroke(raw_s):
                    sc = {k: v for k, v in raw_s.items() if k != '_bounds'}
                    if sc.get('type') != 'image' and not sc.get('src'):
                        sc.pop('src', None)
                    pts = sc.get('points')
                    if isinstance(pts, list) and pts:
                        compact_pts = []
                        for pt in pts:
                            if not isinstance(pt, dict):
                                continue
                            np = {}
                            for pk, pv in pt.items():
                                if pk == 't':
                                    continue
                                if pk in ('x', 'y') and isinstance(pv, (int, float)) and not isinstance(pv, bool):
                                    np[pk] = round(pv, 2)
                                elif pk in ('rx', 'ry') and isinstance(pv, (int, float)) and not isinstance(pv, bool):
                                    np[pk] = round(pv, 4)
                                else:
                                    np[pk] = pv
                            compact_pts.append(np)
                        sc['points'] = compact_pts
                    return sc

                stroke_list = [
                    _compact_overlay_stroke(s) for s in cached_strokes.values()
                    if isinstance(s, dict) and (role == 'teacher' or s.get('layer') != 'teacher')
                ]
                active_page_id = cached_active_page or cached_pages[0].get('id') or 'page_1'
                ctrl = _room_control(lesson_id)
                cached_rev = int(_current_board_revision(lesson_id) or 0)
                light_pages = [
                    {
                        'id': p.get('id'),
                        'title': p.get('title') or f'Страница {idx + 1}',
                        'order': p.get('order', idx),
                        'background': p.get('background') or 'dots',
                        'objects': [],
                    }
                    for idx, p in enumerate(cached_pages)
                    if isinstance(p, dict) and p.get('id')
                ]
                light_doc = {
                    'schema_version': 2,
                    'active_page_id': active_page_id,
                    'pages': light_pages,
                    'presentation': {'mode': 'free', 'control': ctrl},
                    'settings': {'grid': True, 'snap': False},
                }
                return jsonify({
                    'lesson_id': lesson_id,
                    'version': cached_rev,
                    'server_revision': cached_rev,
                    'server_now': int(_dt.now(_tz.utc).timestamp() * 1000),
                    'document': light_doc,
                    'overlay': {
                        'strokes': stroke_list,
                        'pages': cached_pages,
                        'active_page_id': active_page_id,
                    },
                    'bootstrap': True,
                    'permissions': {
                        'role': role,
                        'can_edit': role == 'teacher' or (role == 'student' and bool(ctrl.get('student_editing', True))),
                        'can_present': role == 'teacher',
                        'can_lock': role == 'teacher',
                        'control': ctrl,
                    },
                })
        except Exception:
            pass
    board = get_or_create_board(lesson_id)
    payload = board_payload(board)
    document = payload['document']
    # Read-your-writes on fast F5: if Redis/cache revision is newer than durable PG snapshot
    # (e.g. inside the 1.2s debounce / Celery queue), overlay cached board geometry cleanly.
    try:
        from app.lessons.lesson_socket import _current_board_revision, _load_cached_board_data
        from app.lessons.whiteboard_service import convert_v2_board_to_document
        cached_rev = int(_current_board_revision(lesson_id) or 0)
        db_rev = int(payload.get('version') or 0)
        if cached_rev > db_rev:
            cached_strokes, cached_pages, cached_active_page = _load_cached_board_data(lesson_id)
            if cached_pages:
                stroke_list = [s for s in cached_strokes.values() if isinstance(s, dict)]
                live_doc = convert_v2_board_to_document(
                    stroke_list, cached_pages, cached_active_page, include_teacher=(role == 'teacher')
                )
                prev_pages = {p.get('id'): p for p in document.get('pages', []) if isinstance(p, dict)}
                document['pages'] = [
                    {**prev_pages.get(p.get('id'), {}), **p}
                    for p in live_doc.get('pages', [])
                ]
                document['active_page_id'] = live_doc.get('active_page_id') or document.get('active_page_id')
                payload['version'] = cached_rev
        payload['server_revision'] = max(int(payload.get('version') or 0), cached_rev)
    except Exception:
        payload.setdefault('server_revision', int(payload.get('version') or 0))
    _filter_whiteboard_payload_for_viewer(lesson_id, payload, role)
    active_page_id = document.get('active_page_id')
    payload['permissions'] = {
        'role': role,
        'can_edit': role == 'teacher' or (role == 'student' and can_student_edit_page(document, active_page_id)),
        'can_present': role == 'teacher',
        'can_lock': role == 'teacher',
        'control': document.get('presentation', {}).get('control', {}),
    }
    return jsonify(payload)


def _whiteboard_private_ids(lesson_id: int) -> set[str]:
    from app.lessons.lesson_socket import _load_cached_board_strokes

    return {
        str(stroke_id) for stroke_id, stroke in _load_cached_board_strokes(lesson_id).items()
        if isinstance(stroke, dict) and stroke.get('layer') == 'teacher'
    }


def _filter_whiteboard_payload_for_viewer(lesson_id: int, payload: dict, role: str) -> dict:
    if role == 'teacher':
        return payload
    private_ids = _whiteboard_private_ids(lesson_id)
    document = payload.get('document') or {}
    for page in document.get('pages', []):
        page['objects'] = [
            item for item in page.get('objects', [])
            if str(item.get('id')) not in private_ids
            and (item.get('data') or {}).get('layer') != 'teacher'
        ]
    return payload


def _save_whiteboard_asset_bytes(lesson_id: int, raw: bytes, filename: str, mime_type: str) -> dict:
    safe_name = secure_filename(filename) or 'material'
    extension = os.path.splitext(safe_name)[1].lower()[:12]
    stored_name = f'board-{uuid.uuid4().hex}{extension}'
    root = _lesson_material_root(lesson_id)
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, stored_name), 'wb') as target:
        target.write(raw)
    return {
        'name': safe_name,
        'url': url_for('lessons.lesson_whiteboard_asset', lesson_id=lesson_id, filename=stored_name),
        'mime_type': mime_type,
        'size': len(raw),
    }


def _materialize_import_assets(lesson_id: int, pages: list[dict]) -> None:
    for page in pages:
        for item in page.get('objects', []):
            data = item.get('data') if isinstance(item.get('data'), dict) else {}
            data_url = data.get('data_url')
            if not isinstance(data_url, str) or not data_url.startswith('data:'):
                continue
            header, encoded = data_url.split(',', 1) if ',' in data_url else ('', '')
            match = re.match(r'data:([^;]+);base64$', header, re.IGNORECASE)
            if not match:
                data.pop('data_url', None)
                continue
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                data.pop('data_url', None)
                continue
            if len(raw) > 20 * 1024 * 1024:
                raise WhiteboardOperationError('Встроенный материал превышает лимит 20 МБ')
            mime_type = match.group(1).lower()
            if not (mime_type.startswith('image/') or mime_type == 'application/pdf'):
                data.pop('data_url', None)
                continue
            if mime_type == 'application/pdf' and not raw.startswith(b'%PDF-'):
                raise WhiteboardOperationError('Встроенный PDF содержит некорректные данные')
            if mime_type == 'image/svg+xml':
                lowered = raw.lower()
                if b'<script' in lowered or re.search(rb'\bon\w+\s*=|javascript:', lowered):
                    raise WhiteboardOperationError('SVG содержит запрещённый скрипт или обработчик события')
            extension = mimetypes.guess_extension(mime_type) or '.bin'
            original_name = secure_filename(str(data.get('name') or 'imported'))
            stem = os.path.splitext(original_name)[0] or 'imported'
            asset = _save_whiteboard_asset_bytes(lesson_id, raw, f'{stem}{extension}', mime_type)
            data.update(asset)
            data.pop('data_url', None)
            item['data'] = data


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/export', methods=['GET'])
@login_required
def lesson_whiteboard_export(lesson_id: int):
    _lesson, role = _whiteboard_access(lesson_id)
    export_format = (request.args.get('format') or 'boostudy').lower()
    scope = (request.args.get('scope') or 'all').lower()
    if export_format not in {'boostudy', 'excalidraw', 'svg', 'pdf'}:
        return jsonify({'error': 'Неподдерживаемый формат экспорта'}), 400
    if scope not in {'all', 'page', 'frame'}:
        return jsonify({'error': 'Неподдерживаемая область экспорта'}), 400
    try:
        from app.lessons.whiteboard_service import get_or_create_board, board_payload, convert_v2_board_to_document
        from app.lessons.lesson_socket import _load_cached_board_strokes, _load_cached_board_pages, _load_cached_board_active_page

        # Load authoritative live V2 board data
        v2_strokes = list(_load_cached_board_strokes(lesson_id).values())
        v2_pages = _load_cached_board_pages(lesson_id)
        v2_active = _load_cached_board_active_page(lesson_id)

        # A portable board is shared lesson material. Teacher draft geometry
        # must stay in the room's private layer and never become public on re-import.
        include_teacher = False
        if v2_strokes:
            raw_document = convert_v2_board_to_document(v2_strokes, v2_pages, v2_active, include_teacher=include_teacher)
        else:
            board = get_or_create_board(lesson_id)
            raw_document = board_payload(board)['document']
            if raw_document.get("pages"):
                # The legacy document may also contain teacher-only objects.
                for p in raw_document["pages"]:
                    p["objects"] = [o for o in p.get("objects", []) if (o.get("data") or {}).get("layer") != "teacher"]

        document = _whiteboard_export_document(raw_document, scope, request.args.get('page_id'), request.args.get('frame_id'))
        page_name = (document.get('pages') or [{}])[0].get('title') or 'boostudy-board'
        stem = re.sub(r'[^\w\-а-яА-ЯёЁ]+', '-', str(page_name), flags=re.UNICODE).strip('-') or 'boostudy-board'
        if export_format == 'boostudy':
            _embed_board_assets(lesson_id, document)
            raw = json.dumps({'format': 'boostudy.board', 'format_version': 1, 'exported_at': moscow_now().isoformat(), 'document': document}, ensure_ascii=False, indent=2).encode('utf-8')
            return send_file(BytesIO(raw), mimetype='application/json', as_attachment=True, download_name=f'{stem}.boostudy.json')
        if export_format == 'excalidraw':
            payload = excalidraw_export(document)
            for element in payload.get('elements', []):
                if element.get('type') != 'image':
                    continue
                custom = element.get('customData') if isinstance(element.get('customData'), dict) else {}
                path = _lesson_asset_path(lesson_id, custom.get('url'))
                if not path:
                    continue
                try:
                    with open(path, 'rb') as source:
                        raw_asset = source.read()
                    mime_type = custom.get('mime_type') or mimetypes.guess_type(path)[0] or 'application/octet-stream'
                    payload['files'][element.get('fileId')] = {'mimeType': mime_type, 'id': element.get('fileId'), 'dataURL': f'data:{mime_type};base64,{base64.b64encode(raw_asset).decode("ascii")}', 'created': int(moscow_now().timestamp() * 1000)}
                except OSError:
                    continue
            raw = json.dumps(payload, ensure_ascii=False, indent=2).encode('utf-8')
            return send_file(BytesIO(raw), mimetype='application/json', as_attachment=True, download_name=f'{stem}.excalidraw')
        if export_format == 'svg':
            raw = _whiteboard_svg(document).encode('utf-8')
            return send_file(BytesIO(raw), mimetype='image/svg+xml', as_attachment=True, download_name=f'{stem}.svg')
        try:
            raw = _whiteboard_pdf(lesson_id, document)
        except RuntimeError as error:
            return jsonify({'error': str(error)}), 503
        return send_file(BytesIO(raw), mimetype='application/pdf', as_attachment=True, download_name=f'{stem}.pdf')
    except WhiteboardOperationError as error:
        return jsonify({'error': str(error)}), 400


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/import', methods=['POST'])
@login_required
def lesson_whiteboard_import(lesson_id: int):
    _lesson, role = _whiteboard_access(lesson_id)
    if role != 'teacher':
        return jsonify({'error': 'Импорт памяток доступен только преподавателю'}), 403
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Файл не выбран'}), 400
    raw = uploaded.read()
    if len(raw) > 20 * 1024 * 1024:
        return jsonify({'error': 'Максимальный размер файла — 20 МБ'}), 413
    filename = secure_filename(uploaded.filename) or 'boostudy-import'
    extension = os.path.splitext(filename)[1].lower()
    warnings: list[str] = []
    converted_count = 0
    try:
        if extension in {'.boostudy', '.json'} or uploaded.mimetype in {'application/json', 'application/vnd.boostudy.board+json'}:
            payload = json.loads(raw.decode('utf-8-sig'))
            pages, warnings, converted_count = import_boostudy_payload(payload)
        elif extension == '.excalidraw':
            payload = json.loads(raw.decode('utf-8-sig'))
            pages, warnings, converted_count = import_excalidraw_payload(payload, filename)
        elif extension == '.pdf' or uploaded.mimetype == 'application/pdf':
            if not raw.startswith(b'%PDF-'):
                raise WhiteboardOperationError('PDF содержит некорректные данные')
            asset = _save_whiteboard_asset_bytes(lesson_id, raw, filename, 'application/pdf')
            pages, warnings, converted_count = normalize_import_pages([{'id': 'pdf-page', 'title': os.path.splitext(filename)[0], 'objects': [{'id': 'pdf-material', 'type': 'file', 'x': 120, 'y': 120, 'width': 720, 'height': 480, 'locked': True, 'data': asset}]}])
        elif extension == '.svg' or uploaded.mimetype == 'image/svg+xml':
            lowered = raw.lower()
            if b'<script' in lowered or re.search(rb'\bon\w+\s*=|javascript:', lowered):
                raise WhiteboardOperationError('SVG содержит запрещённый скрипт или обработчик события')
            asset = _save_whiteboard_asset_bytes(lesson_id, raw, filename, 'image/svg+xml')
            pages, warnings, converted_count = normalize_import_pages([{'id': 'svg-page', 'title': os.path.splitext(filename)[0], 'objects': [{'id': 'svg-material', 'type': 'image', 'x': 120, 'y': 120, 'width': 720, 'height': 480, 'locked': True, 'data': asset}]}])
        else:
            raise WhiteboardOperationError('Поддерживаются .boostudy.json, .excalidraw, .pdf и .svg')
        _materialize_import_assets(lesson_id, pages)
        if request.form.get('room_mode') == '1':
            from app.lessons.lesson_socket import import_room_board_pages

            try:
                document, version = import_room_board_pages(lesson_id, pages, current_user.id)
            except ValueError as error:
                return jsonify({'error': str(error)}), 422
            return jsonify({
                'success': True, 'imported_page_ids': [page['id'] for page in pages],
                'warnings': warnings, 'converted_count': converted_count,
                'document': document, 'version': version, 'accepted': True,
            })
        board = get_or_create_board(lesson_id)
        operation = {'operation_id': uuid.uuid4().hex, 'type': 'page.import', 'pages': pages, 'warnings': warnings, 'converted_count': converted_count}
        result, accepted = persist_operations(board, [operation], current_user.id, request.headers.get('X-Client-ID'), board.document_version, role)
        socketio = getattr(current_app, 'socketio', None)
        if socketio:
            socketio.emit('whiteboard_operations', {'lesson_id': lesson_id, 'client_id': request.headers.get('X-Client-ID'), 'version': result['version'], 'operations': [operation]}, room=f'lesson:{lesson_id}', namespace='/lesson')
        return jsonify({'success': True, 'imported_page_ids': [page['id'] for page in pages], 'warnings': warnings, 'converted_count': converted_count, 'document': result['document'], 'version': result['version'], 'accepted': accepted})
    except (UnicodeDecodeError, json.JSONDecodeError):
        return jsonify({'error': 'Файл содержит некорректный JSON'}), 400
    except WhiteboardOperationError as error:
        return jsonify({'error': str(error)}), 400


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/operations', methods=['POST'])
@login_required
def lesson_whiteboard_operations(lesson_id: int):
    """Принимает типизированные операции и рассылает их участникам комнаты."""
    _lesson, role = _whiteboard_access(lesson_id)
    board = get_or_create_board(lesson_id)
    payload = request.get_json(silent=True) or {}
    operations = payload.get('operations') if isinstance(payload.get('operations'), list) else [payload]
    normalized = []
    for operation in operations:
        if not isinstance(operation, dict):
            return jsonify({'error': 'Операция должна быть объектом'}), 400
        item = dict(operation)
        item.setdefault('operation_id', uuid.uuid4().hex)
        normalized.append(item)
    if role == 'parent':
        return jsonify({'error': 'Родитель может просматривать доску, но не изменять её'}), 403
    private_ids = _whiteboard_private_ids(lesson_id)
    private_ids.update(
        str(obj.get('id'))
        for page in board_payload(board)['document'].get('pages', [])
        for obj in page.get('objects', [])
        if (obj.get('data') or {}).get('layer') == 'teacher'
    )

    def requests_private_layer(value, depth=0):
        if depth > 8:
            return False
        if isinstance(value, dict):
            return value.get('layer') == 'teacher' or any(requests_private_layer(part, depth + 1) for part in value.values())
        if isinstance(value, list):
            return any(requests_private_layer(part, depth + 1) for part in value)
        return False

    for item in normalized:
        if requests_private_layer(item):
            return jsonify({'error': 'Приватный слой управляется в BooCanvas'}), 400
        object_ids = [str(item.get('object_id') or '')]
        object_ids.extend(str(entry.get('object_id') or '') for entry in item.get('updates') or [] if isinstance(entry, dict))
        object_ids.extend(str(object_id) for object_id in item.get('deletes') or [])
        if private_ids.intersection(object_ids):
            return jsonify({'error': 'Приватный объект управляется в BooCanvas'}), 403
    try:
        result, accepted = persist_operations(
            board,
            normalized,
            current_user.id,
            payload.get('client_id'),
            payload.get('base_version'),
            role,
        )
    except WhiteboardConflict as conflict:
        conflict_payload = {'error': 'conflict', 'version': conflict.version, 'document': conflict.document}
        return jsonify(_filter_whiteboard_payload_for_viewer(lesson_id, conflict_payload, role)), 409
    except WhiteboardOperationError as error:
        return jsonify({'error': str(error)}), 400
    accepted_set = set(accepted)
    accepted_operations = [item for item in normalized if item['operation_id'] in accepted_set]
    try:
        from app.lessons.lesson_socket import _advance_board_revision_to
        _advance_board_revision_to(lesson_id, int(result.get('version') or 0))
    except Exception:
        pass
    socketio = getattr(current_app, 'socketio', None)
    if socketio:
        socketio.emit(
            'whiteboard_operations',
            {
                'lesson_id': lesson_id,
                'client_id': payload.get('client_id'),
                'version': result['version'],
                'operations': accepted_operations,
            },
            room=f'lesson:{lesson_id}',
            namespace='/lesson',
        )
    return jsonify(_filter_whiteboard_payload_for_viewer(lesson_id, {'accepted': accepted, **result}, role))


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/history', methods=['GET'])
@login_required
def lesson_whiteboard_history(lesson_id: int):
    _lesson, role = _whiteboard_access(lesson_id)
    if role != 'teacher':
        return jsonify({'error': 'История операций доступна только преподавателю'}), 403
    board = get_or_create_board(lesson_id)
    rows = LessonWhiteboardOperation.query.filter_by(whiteboard_id=board.id).order_by(LessonWhiteboardOperation.version.desc()).limit(100).all()
    return jsonify({'version': board.document_version or 0, 'operations': [
        {
            'operation_id': row.operation_id,
            'version': row.version,
            'type': row.operation_type,
            'payload': row.payload,
            'user_id': row.user_id,
            'created_at': row.created_at.isoformat() if row.created_at else None,
        }
        for row in reversed(rows)
    ]})


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/assets', methods=['POST'])
@login_required
def lesson_whiteboard_asset_upload(lesson_id: int):
    _lesson, role = _whiteboard_access(lesson_id)
    if role == 'parent':
        return jsonify({'error': 'Недостаточно прав'}), 403
    uploaded = request.files.get('file')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Файл не выбран'}), 400
    content_type = (uploaded.mimetype or '').lower()
    if not (content_type.startswith('image/') or content_type == 'application/pdf'):
        return jsonify({'error': 'Поддерживаются изображения, SVG и PDF'}), 415
    raw = uploaded.read()
    if len(raw) > 20 * 1024 * 1024:
        return jsonify({'error': 'Максимальный размер файла — 20 МБ'}), 413
    if content_type == 'image/svg+xml':
        svg_text = raw.decode('utf-8', errors='ignore')
        if re.search(r'<\s*script\b|\bon[a-z]+\s*=|javascript\s*:', svg_text, flags=re.IGNORECASE):
            return jsonify({'error': 'SVG содержит запрещённый HTML или JavaScript'}), 400
    filename = secure_filename(uploaded.filename) or 'material'
    extension = os.path.splitext(filename)[1].lower()[:12]
    stored_name = f'board-{uuid.uuid4().hex}{extension}'
    root = _lesson_material_root(lesson_id)
    os.makedirs(root, exist_ok=True)
    with open(os.path.join(root, stored_name), 'wb') as target:
        target.write(raw)
    return jsonify({
        'asset': {
            'name': filename,
            'url': url_for('lessons.lesson_whiteboard_asset', lesson_id=lesson_id, filename=stored_name),
            'mime_type': content_type,
            'size': len(raw),
        }
    }), 201


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/assets/<path:filename>', methods=['GET'])
@login_required
def lesson_whiteboard_asset(lesson_id: int, filename: str):
    _whiteboard_access(lesson_id)
    return send_from_directory(_lesson_material_root(lesson_id), filename, as_attachment=False)


@lessons_bp.route('/sandbox/lesson_room/<int:lesson_id>')
@login_required
def legacy_lesson_room_redirect(lesson_id: int):
    """Keep historical bookmarks without ever rendering the retired sandbox URL."""
    return redirect(url_for('lessons.lesson_interactive_room', lesson_id=lesson_id), code=302)


@lessons_bp.route('/lesson/<int:lesson_id>/classwork-tasks')
@login_required
def lesson_classwork_view(lesson_id):
    """Совместимый адрес: классная работа живёт только в V2-комнате урока."""
    return redirect(url_for('lessons.lesson_interactive_room', lesson_id=lesson_id, pane='work'))

@lessons_bp.route('/lesson/<int:lesson_id>/exam-tasks')
@login_required
def lesson_exam_view(lesson_id):
    """Проверочные работы выдаются через раздел «Задания». Редирект на создание работы по уроку."""
    return redirect(url_for(
        'assignments.assignment_create',
        source='lesson',
        lesson_id=lesson_id,
        assignment_type='exam',
    ))


@lessons_bp.route('/lesson/<int:lesson_id>/review-summary/<assignment_type>', methods=['POST'])
@login_required
@check_access('assignment.grade')
def lesson_review_summary_save(lesson_id: int, assignment_type: str):
    """Сохранение итогов проверки по уроку (для конкретного типа работ)."""
    assignment_type = (assignment_type or '').strip().lower()
    if assignment_type not in {'homework', 'classwork', 'exam'}:
        return jsonify({'success': False, 'error': 'Некорректный тип'}), 400

    lesson = Lesson.query.options(
        db.joinedload(Lesson.student),
        db.joinedload(Lesson.homework_tasks).joinedload(LessonTask.attempts),
    ).get_or_404(lesson_id)

    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope)
        if lesson.student_id not in accessible_student_ids:
            return jsonify({'success': False, 'error': 'Forbidden'}), 403

    data = request.get_json(silent=True) or {}
    percent = data.get('percent', None)
    notes = (data.get('notes') or '').strip()
    summary_status = (data.get('status') or '').strip().lower()
    score = data.get('score', None)
    max_score = data.get('max_score', None)
    grade_text = (data.get('grade_text') or '').strip()
    weight = data.get('weight', None)

    if percent is not None:
        try:
            percent = int(percent)
        except Exception:
            return jsonify({'success': False, 'error': 'percent должен быть числом'}), 400
        if percent < 0 or percent > 100:
            return jsonify({'success': False, 'error': 'percent должен быть 0..100'}), 400

    if summary_status and summary_status not in {'graded', 'returned', 'submitted'}:
        return jsonify({'success': False, 'error': 'Некорректный статус'}), 400

    if score is not None:
        try:
            score = int(score)
        except Exception:
            return jsonify({'success': False, 'error': 'score должен быть числом'}), 400
        if score < 0:
            return jsonify({'success': False, 'error': 'score должен быть >= 0'}), 400

    if max_score is not None:
        try:
            max_score = int(max_score)
        except Exception:
            return jsonify({'success': False, 'error': 'max_score должен быть числом'}), 400
        if max_score < 0:
            return jsonify({'success': False, 'error': 'max_score должен быть >= 0'}), 400
        if score is not None and max_score and score > max_score:
            return jsonify({'success': False, 'error': 'score не может быть больше max_score'}), 400

    if weight is not None:
        try:
            weight = int(weight)
        except Exception:
            return jsonify({'success': False, 'error': 'weight должен быть числом'}), 400
        if weight < 1 or weight > 10:
            return jsonify({'success': False, 'error': 'weight должен быть 1..10'}), 400

    summaries = lesson.review_summaries or {}
    if not isinstance(summaries, dict):
        summaries = {}

    payload = {
        'percent': percent,
        'notes': notes,
        'status': summary_status or None,
        'score': score,
        'max_score': max_score,
        'grade_text': grade_text or None,
        'weight': weight,
        'updated_at': moscow_now().isoformat()
    }
    summaries[assignment_type] = payload
    lesson.review_summaries = summaries

    try:
        if payload.get('status') in ('graded', 'returned'):
            q = LessonTask.query.filter(LessonTask.lesson_id == lesson.lesson_id)
            if assignment_type == 'homework':
                q = q.filter((LessonTask.assignment_type == 'homework') | (LessonTask.assignment_type.is_(None)))
            else:
                q = q.filter(LessonTask.assignment_type == assignment_type)

            if payload.get('status') == 'graded':
                q = q.filter(LessonTask.status.in_(['submitted', 'returned']))
                q.update({'status': 'graded'}, synchronize_session=False)
            elif payload.get('status') == 'returned':
                q = q.filter(LessonTask.status.in_(['submitted']))
                q.update({'status': 'returned'}, synchronize_session=False)
    except Exception as e:
        logger.warning(f"Could not bulk update LessonTask statuses from review summary: {e}")

    try:
        _upsert_gradebook_from_lesson_review(lesson, assignment_type, payload, actor_user_id=current_user.id)
    except Exception as e:
        logger.warning(f"Could not upsert gradebook entry from lesson review: {e}")

    try:
        st = lesson.student
        if st and payload.get('status') in ('graded', 'returned'):
            if payload.get('status') == 'graded':
                title = 'Итог по уроку сохранён'
                kind = 'lesson_review_graded'
            else:
                title = 'Урок возвращён на доработку'
                kind = 'lesson_review_returned'
            notify_student_and_parents(
                st,
                kind=kind,
                title=title,
                body=(payload.get('notes') or '').strip() or None,
                link_url=url_for('lessons.lesson_classwork_view', lesson_id=lesson.lesson_id),
                meta={'lesson_id': lesson.lesson_id, 'assignment_type': assignment_type, 'status': payload.get('status')},
            )
    except Exception as e:
        logger.warning(f"Failed to notify student about lesson review summary: {e}")

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Failed to save review summary: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Ошибка сохранения'}), 500

    return jsonify({'success': True, 'summary': summaries[assignment_type]})


@lessons_bp.route('/reviews/queue')
@login_required
@check_access('assignment.grade')
def review_queue():
    """
    Единый журнал проверок преподавателя:
    - задачи в классной комнате (LessonTask)
    - работы новой системы (Submission/Assignment)
    Показывает очередь "что проверить" с фильтрами.
    """
    status = (request.args.get('status') or 'submitted').strip().lower()
    source = (request.args.get('source') or 'all').strip().lower()  # all|lessons|assignments
    assignment_type = (request.args.get('assignment_type') or '').strip().lower()  # homework|classwork|exam
    student_query = (request.args.get('student') or '').strip()
    lesson_id = request.args.get('lesson_id', type=int)
    assignment_id = request.args.get('assignment_id', type=int)
    course_id = request.args.get('course_id', type=int)
    manual_only = (request.args.get('manual_only') or '').strip().lower() in {'1', 'true', 'yes', 'on'}

    try:
        lesson_id = int(lesson_id) if lesson_id else None
    except Exception:
        lesson_id = None
    try:
        assignment_id = int(assignment_id) if assignment_id else None
    except Exception:
        assignment_id = None

    allowed_statuses = {'submitted', 'returned', 'graded', 'pending'}
    if status not in allowed_statuses:
        status = 'submitted'

    if source not in {'all', 'lessons', 'assignments'}:
        source = 'all'

    if manual_only:
        # Compatibility with the retired tutor queue: it contained only work
        # explicitly sent to manual checking, never lesson-task attempts.
        source = 'assignments'
        status = 'submitted'

    allowed_types = {'homework', 'classwork', 'exam'}
    if assignment_type and assignment_type not in allowed_types:
        assignment_type = ''

    scope = get_user_scope(current_user)
    accessible_student_ids = None
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope) or []

    status_counts_lessons = {'submitted': 0, 'returned': 0, 'graded': 0, 'pending': 0}
    status_counts_assignments = {'submitted': 0, 'returned': 0, 'graded': 0, 'pending': 0}

    try:
        ql = LessonTask.query.join(Lesson, Lesson.lesson_id == LessonTask.lesson_id).join(Student, Student.student_id == Lesson.student_id)
        if lesson_id:
            ql = ql.filter(Lesson.lesson_id == int(lesson_id))
        if student_query:
            ql = ql.filter(Student.name.ilike(f'%{student_query}%'))
        if accessible_student_ids is not None:
            if not accessible_student_ids:
                ql = ql.filter(False)
            else:
                ql = ql.filter(Lesson.student_id.in_(accessible_student_ids))
        rows = ql.with_entities(LessonTask.status, db.func.count(LessonTask.lesson_task_id)).group_by(LessonTask.status).all()
        for st, cnt in rows:
            key = (st or '').strip().lower()
            if key in status_counts_lessons:
                status_counts_lessons[key] = int(cnt or 0)
    except Exception:
        pass

    try:
        qs0 = Submission.query.join(Student, Student.student_id == Submission.student_id).join(Assignment, Assignment.assignment_id == Submission.assignment_id)
        if assignment_id:
            qs0 = qs0.filter(Assignment.assignment_id == int(assignment_id))
        if course_id:
            qs0 = qs0.filter(Assignment.exam_course_id == int(course_id))
        if student_query:
            qs0 = qs0.filter(Student.name.ilike(f'%{student_query}%'))
        if not scope.get('can_see_all'):
            qs0 = qs0.filter(Assignment.created_by_id == current_user.id)
            if accessible_student_ids is not None:
                if not accessible_student_ids:
                    qs0 = qs0.filter(False)
                else:
                    qs0 = qs0.filter(Submission.student_id.in_(accessible_student_ids))
        rows2 = qs0.with_entities(Submission.status, db.func.count(Submission.submission_id)).group_by(Submission.status).all()
        raw = { (s or '').upper(): int(c or 0) for s, c in rows2 }
        if manual_only:
            status_counts_assignments['submitted'] = raw.get('NEEDS_MANUAL_REVIEW', 0)
        else:
            status_counts_assignments['submitted'] = raw.get('SUBMITTED', 0) + raw.get('NEEDS_MANUAL_REVIEW', 0)
            status_counts_assignments['returned'] = raw.get('RETURNED', 0)
            status_counts_assignments['graded'] = raw.get('GRADED', 0)
            status_counts_assignments['pending'] = raw.get('ASSIGNED', 0) + raw.get('IN_PROGRESS', 0)
    except Exception:
        pass

    if source == 'lessons':
        status_counts = status_counts_lessons
    elif source == 'assignments':
        status_counts = status_counts_assignments
    else:
        status_counts = {
            k: int(status_counts_lessons.get(k, 0)) + int(status_counts_assignments.get(k, 0))
            for k in ['submitted', 'returned', 'graded', 'pending']
        }

    # Tab counts (for active status)
    tab_counts = {'all': 0, 'homework': 0, 'classwork': 0, 'exam': 0}
    if source in {'all', 'lessons'}:
        try:
            ql_tab = LessonTask.query.join(Lesson, Lesson.lesson_id == LessonTask.lesson_id).join(Student, Student.student_id == Lesson.student_id)
            ql_tab = ql_tab.filter(LessonTask.status == status)
            if lesson_id:
                ql_tab = ql_tab.filter(Lesson.lesson_id == int(lesson_id))
            if student_query:
                ql_tab = ql_tab.filter(Student.name.ilike(f'%{student_query}%'))
            if accessible_student_ids is not None:
                if not accessible_student_ids:
                    ql_tab = ql_tab.filter(False)
                else:
                    ql_tab = ql_tab.filter(Lesson.student_id.in_(accessible_student_ids))
            
            rows_l = ql_tab.with_entities(LessonTask.assignment_type, db.func.count(LessonTask.lesson_task_id)).group_by(LessonTask.assignment_type).all()
            for atype, cnt in rows_l:
                cnt_val = int(cnt or 0)
                at_key = (atype or '').strip().lower()
                if not at_key or at_key == 'homework':
                    tab_counts['homework'] += cnt_val
                elif at_key == 'classwork':
                    tab_counts['classwork'] += cnt_val
                elif at_key == 'exam':
                    tab_counts['exam'] += cnt_val
                tab_counts['all'] += cnt_val
        except Exception as e:
            logger.error(f"Error querying LessonTask tab counts: {e}")

    if source in {'all', 'assignments'}:
        try:
            qs_tab = Submission.query.join(Student, Student.student_id == Submission.student_id).join(Assignment, Assignment.assignment_id == Submission.assignment_id)
            status_map = {
                'submitted': ['SUBMITTED', 'NEEDS_MANUAL_REVIEW'],
                'returned': ['RETURNED'],
                'graded': ['GRADED'],
                'pending': ['ASSIGNED', 'IN_PROGRESS'],
            }
            statuses = ['NEEDS_MANUAL_REVIEW'] if manual_only else status_map.get(status, ['SUBMITTED', 'NEEDS_MANUAL_REVIEW'])
            qs_tab = qs_tab.filter(Submission.status.in_(statuses))
            if assignment_id:
                qs_tab = qs_tab.filter(Assignment.assignment_id == int(assignment_id))
            if course_id:
                qs_tab = qs_tab.filter(Assignment.exam_course_id == int(course_id))
            if student_query:
                qs_tab = qs_tab.filter(or_(
                    Student.name.ilike(f'%{student_query}%'),
                    Assignment.title.ilike(f'%{student_query}%'),
                ))
            if not scope.get('can_see_all'):
                qs_tab = qs_tab.filter(Assignment.created_by_id == current_user.id)
                if accessible_student_ids is not None:
                    if not accessible_student_ids:
                        qs_tab = qs_tab.filter(False)
                    else:
                        qs_tab = qs_tab.filter(Submission.student_id.in_(accessible_student_ids))
            
            rows_a = qs_tab.with_entities(Assignment.assignment_type, db.func.count(Submission.submission_id)).group_by(Assignment.assignment_type).all()
            for atype, cnt in rows_a:
                cnt_val = int(cnt or 0)
                at_key = (atype or '').strip().lower()
                if at_key in ['homework', 'classwork', 'exam']:
                    tab_counts[at_key] += cnt_val
                else:
                    tab_counts['homework'] += cnt_val
                tab_counts['all'] += cnt_val
        except Exception as e:
            logger.error(f"Error querying Submission tab counts: {e}")

    lesson_cards = []
    if source in {'all', 'lessons'}:
        q = LessonTask.query.options(
            db.joinedload(LessonTask.lesson).joinedload(Lesson.student),
            db.joinedload(LessonTask.task),
        ).join(Lesson, Lesson.lesson_id == LessonTask.lesson_id).join(Student, Student.student_id == Lesson.student_id)

        q = q.filter(LessonTask.status == status)
        if lesson_id:
            q = q.filter(Lesson.lesson_id == int(lesson_id))
        if assignment_type:
            q = q.filter((LessonTask.assignment_type == assignment_type) | (LessonTask.assignment_type.is_(None) if assignment_type == 'homework' else False))

        if student_query:
            q = q.filter(Student.name.ilike(f'%{student_query}%'))

        if accessible_student_ids is not None:
            if not accessible_student_ids:
                q = q.filter(False)
            else:
                q = q.filter(Lesson.student_id.in_(accessible_student_ids))

        by_lesson = {}
        tasks = q.order_by(Lesson.lesson_date.desc(), LessonTask.lesson_task_id.asc()).all()
        for lt in tasks:
            if not lt.lesson:
                continue
            lid = lt.lesson.lesson_id
            if lid not in by_lesson:
                by_lesson[lid] = {
                    'lesson': lt.lesson,
                    'student': lt.lesson.student,
                    'tasks': [],
                    '_seen_task_ids': set(),
                }
            try:
                tid = int(getattr(lt, 'lesson_task_id', 0) or 0)
            except Exception:
                tid = 0
            if tid and tid in by_lesson[lid]['_seen_task_ids']:
                continue
            if tid:
                by_lesson[lid]['_seen_task_ids'].add(tid)
            by_lesson[lid]['tasks'].append(lt)

        for item in by_lesson.values():
            try:
                item.pop('_seen_task_ids', None)
            except Exception:
                pass
            lesson_cards.append(item)
        lesson_cards.sort(key=lambda x: (x['lesson'].lesson_date or moscow_now()), reverse=True)

    assignment_cards = []
    if source in {'all', 'assignments'}:
        status_map = {
            'submitted': ['SUBMITTED', 'NEEDS_MANUAL_REVIEW'],
            'returned': ['RETURNED'],
            'graded': ['GRADED'],
            'pending': ['ASSIGNED', 'IN_PROGRESS'],
        }
        statuses = ['NEEDS_MANUAL_REVIEW'] if manual_only else status_map.get(status, ['SUBMITTED', 'NEEDS_MANUAL_REVIEW'])

        qs = Submission.query.options(
            db.joinedload(Submission.assignment),
            db.joinedload(Submission.student),
        ).join(Student, Student.student_id == Submission.student_id).join(Assignment, Assignment.assignment_id == Submission.assignment_id)

        qs = qs.filter(Submission.status.in_(statuses))
        if assignment_id:
            qs = qs.filter(Assignment.assignment_id == int(assignment_id))
        if course_id:
            qs = qs.filter(Assignment.exam_course_id == int(course_id))
        if assignment_type:
            qs = qs.filter(Assignment.assignment_type == assignment_type)
        if student_query:
            qs = qs.filter(or_(
                Student.name.ilike(f'%{student_query}%'),
                Assignment.title.ilike(f'%{student_query}%'),
            ))

        if not scope.get('can_see_all'):
            qs = qs.filter(Assignment.created_by_id == current_user.id)
            if accessible_student_ids is not None:
                if not accessible_student_ids:
                    qs = qs.filter(False)
                else:
                    qs = qs.filter(Submission.student_id.in_(accessible_student_ids))

        now_local = moscow_now()

        def _sub_key(s: Submission):
            try:
                deadline = s.assignment.deadline if (s and s.assignment) else None
            except Exception:
                deadline = None
            if deadline is not None and getattr(deadline, 'tzinfo', None) is None:
                deadline = deadline.replace(tzinfo=MOSCOW_TZ)
            overdue_flag = 1 if (deadline and now_local > deadline and (s.status or '').upper() in ['SUBMITTED', 'NEEDS_MANUAL_REVIEW']) else 0
            late_flag = 1 if getattr(s, 'is_late', False) else 0
            dt = (s.submitted_at or s.updated_at or s.assigned_at or now_local)
            return (overdue_flag, late_flag, dt)

        by_assignment = {}
        subs = qs.order_by(Submission.submitted_at.desc().nullslast(), Submission.assigned_at.desc()).limit(400).all()
        for sub in subs:
            a = sub.assignment
            if not a:
                continue
            aid = a.assignment_id
            if aid not in by_assignment:
                by_assignment[aid] = {
                    'assignment': a,
                    'submissions': [],
                    '_sort_key': _sub_key(sub),
                }
            by_assignment[aid]['submissions'].append(sub)
            if _sub_key(sub) > by_assignment[aid]['_sort_key']:
                by_assignment[aid]['_sort_key'] = _sub_key(sub)

        assignment_cards = list(by_assignment.values())
        assignment_cards.sort(key=lambda x: x.get('_sort_key') or (0, 0, now_local), reverse=True)
        for c in assignment_cards:
            c.pop('_sort_key', None)

    return render_template(
        'review_queue.html',
        lesson_cards=lesson_cards,
        assignment_cards=assignment_cards,
        status=status,
        source=source,
        assignment_type=assignment_type,
        student_query=student_query,
        status_counts=status_counts,
        tab_counts=tab_counts,
        lesson_id=lesson_id,
        assignment_id=assignment_id,
        course_id=course_id,
        manual_only=manual_only,
    )


@lessons_bp.route('/tutor/reviews')
@login_required
@check_access('assignment.grade')
def tutor_manual_reviews():
    """Старый URL ручной проверки: сохранить фильтр, но открыть V2-журнал."""
    course_id = request.args.get('course_id', type=int)
    return redirect(url_for(
        'lessons.review_queue',
        source='assignments',
        status='submitted',
        manual_only='1',
        course_id=course_id,
    ), code=302)


@lessons_bp.route('/reviews/lesson-task/<int:lesson_task_id>')
@login_required
@check_access('assignment.grade')
def review_lesson_task(lesson_task_id: int):
    """
    Единый экран проверки конкретной задачи урока (LessonTask),
    чтобы проверка не была размазана по страницам урока.
    """
    if current_user.is_student() or current_user.is_parent():
        return make_response('Forbidden', 403)

    lt = (
        LessonTask.query.options(
            db.joinedload(LessonTask.lesson).joinedload(Lesson.student),
            db.joinedload(LessonTask.task),
            db.joinedload(LessonTask.teacher_comments),
        )
        .filter(LessonTask.lesson_task_id == lesson_task_id)
        .first_or_404()
    )
    lesson = lt.lesson
    if not lesson:
        return make_response('Not found', 404)

    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope)
        if lesson.student_id not in (accessible_student_ids or []):
            return make_response('Forbidden', 403)

    a_type = (lt.assignment_type or 'homework').strip().lower()
    if a_type not in {'homework', 'classwork', 'exam'}:
        a_type = 'homework'

    back_status = (lt.status or 'submitted').strip().lower()
    if back_status not in {'submitted', 'returned', 'graded', 'pending'}:
        back_status = 'submitted'

    return render_template(
        'lesson_task_review.html',
        active_page='review_queue',
        lesson=lesson,
        student=lesson.student,
        lesson_task=lt,
        assignment_type=a_type,
        back_queue_url=url_for(
            'lessons.review_queue',
            source='lessons',
            lesson_id=lesson.lesson_id,
            assignment_type=a_type,
            status=back_status,
        ),
        back_lesson_url=(
            url_for('lessons.lesson_classwork_view', lesson_id=lesson.lesson_id)
            if a_type == 'exam'
            else (
                url_for('lessons.lesson_classwork_view', lesson_id=lesson.lesson_id)
                if a_type == 'classwork'
                else url_for('lessons.lesson_classwork_view', lesson_id=lesson.lesson_id)
            )
        ),
    )


@lessons_bp.route('/reviews/lesson/<int:lesson_id>/bulk', methods=['POST'])
@login_required
@check_access('assignment.grade')
def review_bulk_update_lesson(lesson_id: int):
    """
    Быстрые массовые действия по уроку: отметить все сданные задачи как проверенные или вернуть на доработку.
    """
    action = (request.form.get('action') or '').strip().lower()
    assignment_type = (request.form.get('assignment_type') or '').strip().lower()
    status_filter = (request.form.get('status') or 'submitted').strip().lower()
    student_query = (request.form.get('student') or '').strip()

    if action not in {'mark_graded', 'mark_returned'}:
        flash('Некорректное действие.', 'danger')
        return redirect(url_for('lessons.review_queue', status=status_filter, assignment_type=assignment_type, student=student_query))

    if status_filter != 'submitted':
        flash('Массовые действия доступны только в статусе «Сдано».', 'warning')
        return redirect(url_for('lessons.review_queue', status=status_filter, assignment_type=assignment_type, student=student_query))

    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)

    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope)
        if lesson.student_id not in accessible_student_ids:
            return make_response('Forbidden', 403)

    q = LessonTask.query.filter(LessonTask.lesson_id == lesson_id, LessonTask.status == 'submitted')
    if assignment_type in {'homework', 'classwork', 'exam'}:
        q = q.filter(LessonTask.assignment_type == assignment_type)

    tasks = q.all()
    if not tasks:
        flash('Нет сданных задач для массового действия.', 'info')
        return redirect(url_for('lessons.review_queue', status=status_filter, assignment_type=assignment_type, student=student_query))

    new_status = 'graded' if action == 'mark_graded' else 'returned'
    for lt in tasks:
        lt.status = new_status
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Bulk update failed for lesson {lesson_id}: {e}", exc_info=True)
        flash('Ошибка при массовом обновлении статуса.', 'danger')
        return redirect(url_for('lessons.review_queue', status=status_filter, assignment_type=assignment_type, student=student_query))

    if new_status == 'graded':
        flash('Отмечено как «Проверено».', 'success')
    else:
        flash('Отмечено как «На доработку».', 'success')
    return redirect(url_for('lessons.review_queue', status=status_filter, assignment_type=assignment_type, student=student_query))


@lessons_bp.route('/lesson/<int:lesson_id>/task/<int:lesson_task_id>/teacher-comment/add', methods=['POST'])  # comment
@login_required  # comment
def lesson_task_teacher_comment_add(lesson_id, lesson_task_id):  # comment
    """Добавить комментарий преподавателя (мульти-комментарии)"""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403  # comment
    lesson_task = LessonTask.query.filter_by(lesson_id=lesson_id, lesson_task_id=lesson_task_id).first_or_404()  # comment
    data = request.get_json(silent=True) or {}  # comment
    body = (data.get('body') or '').strip()  # comment
    if not body:  # comment
        return jsonify({'success': False, 'error': 'Пустой комментарий'}), 400  # comment
    comment = LessonTaskTeacherComment(lesson_task_id=lesson_task.lesson_task_id, author_user_id=getattr(current_user, 'id', None), body=body)  # comment
    db.session.add(comment)  # comment
    lesson_task.teacher_comment = body  # comment
    try:  # comment
        db.session.commit()  # comment
    except Exception as e:  # comment
        db.session.rollback()  # comment
        logger.error(f"Failed to add teacher comment: {e}", exc_info=True)  # comment
        return jsonify({'success': False, 'error': 'Ошибка сохранения'}), 500  # comment
    try:  # comment
        if getattr(lesson_task, 'lesson', None) and lesson_task.lesson.student and lesson_task.lesson.student.user_id:  # comment
            notify_student_and_parents(  # comment
                lesson_task.lesson.student,  # comment
                kind='lesson_comment',  # comment
                title='Новый комментарий к заданию урока',  # comment
                body=body,  # comment
                link_url=url_for('lessons.lesson_homework_view', lesson_id=lesson_id) + f'#task-{lesson_task.lesson_task_id}',  # comment
                meta={'lesson_id': lesson_id, 'lesson_task_id': lesson_task.lesson_task_id},  # comment
            )  # comment
    except Exception as notify_err:  # comment
        logger.warning('Failed to notify lesson task comment: %s', notify_err, exc_info=True)  # comment
    tz = 'Europe/Moscow'  # comment
    try:  # comment
        if getattr(current_user, 'profile', None) and current_user.profile.timezone:  # comment
            tz = current_user.profile.timezone  # comment
    except Exception:  # comment
        tz = 'Europe/Moscow'  # comment
    return jsonify({  # comment
        'success': True,  # comment
        'comment': {  # comment
            'comment_id': comment.comment_id,  # comment
            'body': comment.body,  # comment
            'created_at': comment.created_at.isoformat() if comment.created_at else None,  # comment
            'timezone': tz,  # comment
        }  # comment
    })  # comment


@lessons_bp.route('/lesson/teacher-comment/<int:comment_id>/update', methods=['POST'])  # comment
@login_required  # comment
def lesson_task_teacher_comment_update(comment_id):  # comment
    """Редактировать комментарий преподавателя (только автор)."""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403  # comment
    comment = LessonTaskTeacherComment.query.filter_by(comment_id=comment_id).first_or_404()  # comment
    if comment.author_user_id and getattr(current_user, 'id', None) != comment.author_user_id:  # comment
        return jsonify({'success': False, 'error': 'Можно редактировать только свои комментарии'}), 403  # comment
    data = request.get_json(silent=True) or {}  # comment
    body = (data.get('body') or '').strip()  # comment
    if not body:  # comment
        return jsonify({'success': False, 'error': 'Пустой комментарий'}), 400  # comment
    comment.body = body  # comment
    try:  # comment
        lesson_task = LessonTask.query.filter_by(lesson_task_id=comment.lesson_task_id).first()  # comment
        if lesson_task:  # comment
            latest = LessonTaskTeacherComment.query.filter_by(lesson_task_id=lesson_task.lesson_task_id).order_by(LessonTaskTeacherComment.created_at.asc(), LessonTaskTeacherComment.comment_id.asc()).all()  # comment
            if latest and latest[-1].comment_id == comment.comment_id:  # comment
                lesson_task.teacher_comment = body  # comment
        db.session.commit()  # comment
    except Exception as e:  # comment
        db.session.rollback()  # comment
        logger.error(f"Failed to update teacher comment: {e}", exc_info=True)  # comment
        return jsonify({'success': False, 'error': 'Ошибка сохранения'}), 500  # comment
    return jsonify({'success': True, 'comment_id': comment.comment_id, 'body': comment.body})  # comment


@lessons_bp.route('/lesson/teacher-comment/<int:comment_id>/delete', methods=['POST'])  # comment
@login_required  # comment
def lesson_task_teacher_comment_delete(comment_id):  # comment
    """Удалить комментарий преподавателя (только автор)."""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403  # comment
    comment = LessonTaskTeacherComment.query.filter_by(comment_id=comment_id).first_or_404()  # comment
    if comment.author_user_id and getattr(current_user, 'id', None) != comment.author_user_id:  # comment
        return jsonify({'success': False, 'error': 'Можно удалять только свои комментарии'}), 403  # comment
    lesson_task_id = comment.lesson_task_id  # comment
    try:  # comment
        db.session.delete(comment)  # comment
        db.session.commit()  # comment
    except Exception as e:  # comment
        db.session.rollback()  # comment
        logger.error(f"Failed to delete teacher comment: {e}", exc_info=True)  # comment
        return jsonify({'success': False, 'error': 'Ошибка удаления'}), 500  # comment
    try:  # comment
        lesson_task = LessonTask.query.filter_by(lesson_task_id=lesson_task_id).first()  # comment
        if lesson_task:  # comment
            remaining = LessonTaskTeacherComment.query.filter_by(lesson_task_id=lesson_task_id).order_by(LessonTaskTeacherComment.created_at.asc(), LessonTaskTeacherComment.comment_id.asc()).all()  # comment
            lesson_task.teacher_comment = (remaining[-1].body if remaining else None)  # comment
            db.session.commit()  # comment
    except Exception:  # comment
        db.session.rollback()  # comment
    return jsonify({'success': True})  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/tasks/bulk-update', methods=['POST'])  # comment
@login_required  # comment
def lesson_tasks_bulk_update(lesson_id):  # comment
    """Массовое обновление статусов/проверки задач урока (преподаватель)."""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403  # comment
    data = request.get_json(silent=True) or {}  # comment
    task_ids = data.get('task_ids') or []  # comment
    status = (data.get('status') or '').strip().lower()  # comment
    submission_correct = data.get('submission_correct', 'unset')  # comment
    if not isinstance(task_ids, list) or not task_ids:  # comment
        return jsonify({'success': False, 'error': 'Нет выбранных заданий'}), 400  # comment
    if status and status not in ('pending', 'submitted', 'graded', 'returned'):  # comment
        return jsonify({'success': False, 'error': 'Неверный статус'}), 400  # comment
    tasks = LessonTask.query.filter(LessonTask.lesson_id == lesson_id, LessonTask.lesson_task_id.in_(task_ids)).all()  # comment
    if not tasks:  # comment
        return jsonify({'success': False, 'error': 'Задания не найдены'}), 404  # comment
    for t in tasks:  # comment
        if status:  # comment
            t.status = status  # comment
        if submission_correct != 'unset':  # comment
            if submission_correct in (True, False, None):  # comment
                t.submission_correct = submission_correct  # comment
    try:  # comment
        db.session.commit()  # comment
    except Exception as e:  # comment
        db.session.rollback()  # comment
        logger.error(f"Failed bulk update: {e}", exc_info=True)  # comment
        return jsonify({'success': False, 'error': 'Ошибка сохранения'}), 500  # comment
    return jsonify({  # comment
        'success': True,  # comment
        'updated': [  # comment
            {  # comment
                'lesson_task_id': t.lesson_task_id,  # comment
                'status': (t.status or 'pending'),  # comment
                'submission_correct': t.submission_correct,  # comment
            } for t in tasks  # comment
        ]  # comment
    })  # comment


def _get_current_lesson_student(lesson):  # comment
    """Проверяем, что текущий пользователь - ученик этого урока"""  # comment
    if not current_user.is_student():  # comment
        return None  # comment
    student = Student.query.filter_by(user_id=current_user.id).first()
    if not student:
        try:
            student = Student.query.filter(Student.student_id == int(current_user.id)).first()
        except Exception:
            student = None
    if not student:
        return None  # comment
    if student.user_id is None:
        try:
            student.user_id = current_user.id
            db.session.commit()
        except Exception:
            db.session.rollback()
    if student.student_id != lesson.student_id:  # comment
        return None  # comment
    return student  # comment


def _is_submission_finalized(lesson, tasks):  # comment
    """Финализация работы: редактировать уже нечего (все задачи заблокированы по попыткам/статусу)."""  # comment
    if not tasks:
        return getattr(lesson, 'homework_status', None) == 'assigned_done'  # comment
    return not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks)  # comment


def _is_task_editable_for_student(lesson, tasks, task):  # comment
    """Редактирование учеником конкретной задачи с учётом лимита попыток."""  # comment
    status = (task.status or '').lower()
    if status == 'graded':
        return False
    try:
        used = len(task.attempts or [])
    except Exception:
        used = 0
    try:
        max_attempts = int(task.get_effective_max_attempts())
    except Exception:
        max_attempts = 1
    return used < max(1, max_attempts)


def _get_lesson_attempts_attr_names(assignment_type: str):
    at = (assignment_type or 'homework').strip().lower()
    max_attr = {
        'homework': 'homework_max_attempts_default',
        'classwork': 'classwork_max_attempts_default',
        'exam': 'exam_max_attempts_default',
    }.get(at, 'homework_max_attempts_default')
    toggle_attr = {
        'homework': 'allow_task_submit_homework',
        'classwork': 'allow_task_submit_classwork',
        'exam': 'allow_task_submit_exam',
    }.get(at, 'allow_task_submit_homework')
    return max_attr, toggle_attr


def _get_lesson_attempts_default(lesson, assignment_type: str) -> int:
    max_attr, _ = _get_lesson_attempts_attr_names(assignment_type)
    try:
        v = getattr(lesson, max_attr, None)
        if v is not None and int(v) > 0:
            return int(v)
    except Exception:
        pass
    return 1


def _is_task_submit_enabled(lesson, assignment_type: str) -> bool:
    _, toggle_attr = _get_lesson_attempts_attr_names(assignment_type)
    return bool(getattr(lesson, toggle_attr, False))


def _apply_attempts_settings_from_form(lesson, tasks, assignment_type: str) -> None:
    max_attr, toggle_attr = _get_lesson_attempts_attr_names(assignment_type)

    if 'max_attempts_default' in request.form:
        raw = (request.form.get('max_attempts_default') or '').strip()
        if raw == '':
            setattr(lesson, max_attr, None)
        else:
            try:
                n = int(raw)
                if 1 <= n <= 20:
                    setattr(lesson, max_attr, n)
            except (ValueError, TypeError):
                pass

    setattr(
        lesson,
        toggle_attr,
        str(request.form.get('allow_task_submit', '')).strip().lower() in ('1', 'true', 'on', 'yes')
    )

    for t in tasks:
        key = f'max_attempts_{t.lesson_task_id}'
        if key not in request.form:
            continue
        raw = (request.form.get(key) or '').strip()
        if raw == '':
            t.max_attempts = None
            continue
        try:
            n = int(raw)
            if 1 <= n <= 20:
                t.max_attempts = n
        except (ValueError, TypeError):
            pass


def _save_student_submissions(lesson, assignment_type):  # comment
    """Сохраняем ответы ученика (черновик). НЕ считаем автопроверку и не выставляем submission_correct."""  # comment
    tasks = get_sorted_assignments(lesson, assignment_type)  # comment
    for task in tasks:  # comment
        field_name = f'submission_{task.lesson_task_id}'  # comment
        if not _is_task_editable_for_student(lesson, tasks, task):  # comment
            continue  # comment
        if field_name in request.form:  # comment
            value = request.form.get(field_name, '').strip()  # comment
            task.student_submission = value if value else None  # comment
        time_key = f'time_spent_{task.lesson_task_id}'  # comment
        if time_key in request.form:  # comment
            try:  # comment
                sec = int(request.form.get(time_key, 0) or 0)
                if 0 <= sec <= 86400:  # comment
                    task.time_spent_sec = sec  # comment
            except (ValueError, TypeError):  # comment
                pass  # comment
    return tasks  # comment


def _submit_student_submissions(lesson, assignment_type):  # comment
    """Фиксируем ответы ученика и запускаем авто-проверку"""  # comment
    tasks = get_sorted_assignments(lesson, assignment_type)  # comment
    submitted_count = 0
    for task in tasks:  # comment
        if not _is_task_editable_for_student(lesson, tasks, task):  # comment
            continue  # comment
        field_name = f'submission_{task.lesson_task_id}'  # comment
        value = request.form.get(field_name, '').strip()  # comment
        task.student_submission = value if value else None  # comment
        expected = (task.student_answer if task.student_answer else (task.task.answer if task.task and task.task.answer else '')) or ''  # comment
        if not expected:  # comment
            task.submission_correct = False  # comment
            task.status = 'submitted'  # comment
            submitted_count += 1  # comment — считаем как сданное, чтобы не показывать «Нет доступных заданий»
            continue  # comment
        if not value:  # comment
            task.submission_correct = False  # comment
            task.status = 'submitted'  # comment
            submitted_count += 1  # comment
            continue  # comment
        normalized_value = normalize_answer_value(value)  # comment
        normalized_expected = normalize_answer_value(expected)  # comment
        task.submission_correct = normalized_value == normalized_expected and normalized_expected != ''  # comment
        task.status = 'submitted'  # comment
        time_key = f'time_spent_{task.lesson_task_id}'  # comment
        if time_key in request.form:  # comment
            try:  # comment
                sec = int(request.form.get(time_key, 0) or 0)
                if 0 <= sec <= 86400:  # comment
                    task.time_spent_sec = sec  # comment
            except (ValueError, TypeError):  # comment
                pass  # comment
        try:
            _record_lesson_task_attempt(task)
        except Exception as e:
            logger.warning(f"Could not record LessonTaskAttempt for {task.lesson_task_id}: {e}")
        submitted_count += 1  # comment
    if assignment_type == 'homework':  # comment
        lesson.homework_status = 'assigned_done'  # comment
    return tasks, submitted_count  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/homework-tasks/student-save', methods=['POST'])  # comment
@login_required  # comment
def lesson_homework_student_save(lesson_id):  # comment
    """Сохранение ответов ученика (ДЗ)"""  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    if not _get_current_lesson_student(lesson):  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    tasks = get_sorted_assignments(lesson, 'homework')  # comment
    if not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks):
        flash('Работа уже сдана. Изменения заблокированы.', 'warning')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    _save_student_submissions(lesson, 'homework')  # comment
    db.session.commit()  # comment
    flash('Ответы сохранены', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/classwork-tasks/student-save', methods=['POST'])  # comment
@login_required  # comment
def lesson_classwork_student_save(lesson_id):  # comment
    """Сохранение ответов ученика (КР)"""  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    if not _get_current_lesson_student(lesson):  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    tasks = get_sorted_assignments(lesson, 'classwork')  # comment
    if not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks):
        flash('Работа уже сдана. Изменения заблокированы.', 'warning')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    _save_student_submissions(lesson, 'classwork')  # comment
    db.session.commit()  # comment
    flash('Ответы сохранены', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/exam-tasks/student-save', methods=['POST'])  # comment
@login_required  # comment
def lesson_exam_student_save(lesson_id):  # comment
    """Сохранение ответов ученика (Проверочная)"""  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    if not _get_current_lesson_student(lesson):  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    tasks = get_sorted_assignments(lesson, 'exam')  # comment
    if not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks):
        flash('Работа уже сдана. Изменения заблокированы.', 'warning')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    _save_student_submissions(lesson, 'exam')  # comment
    db.session.commit()  # comment
    flash('Ответы сохранены', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/homework-tasks/student-submit', methods=['POST'])  # comment
@login_required  # comment
def lesson_homework_student_submit(lesson_id):  # comment
    """Сдача работы учеником (ДЗ)"""  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    if not _get_current_lesson_student(lesson):  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    tasks = get_sorted_assignments(lesson, 'homework')  # comment
    if not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks):
        flash('Работа уже сдана. Повторная сдача заблокирована.', 'warning')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    _, submitted_count = _submit_student_submissions(lesson, 'homework')  # comment
    if submitted_count <= 0:
        flash('Нет доступных заданий для сдачи.', 'warning')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    db.session.commit()  # comment
    flash('Работа сдана', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/classwork-tasks/student-submit', methods=['POST'])  # comment
@login_required  # comment
def lesson_classwork_student_submit(lesson_id):  # comment
    """Сдача работы учеником (КР)"""  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    if not _get_current_lesson_student(lesson):  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    tasks = get_sorted_assignments(lesson, 'classwork')  # comment
    if not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks):
        flash('Работа уже сдана. Повторная сдача заблокирована.', 'warning')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    _, submitted_count = _submit_student_submissions(lesson, 'classwork')  # comment
    if submitted_count <= 0:
        flash('Нет доступных заданий для сдачи.', 'warning')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    db.session.commit()  # comment
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, 'classwork')
    flash('Работа сдана', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/exam-tasks/student-submit', methods=['POST'])  # comment
@login_required  # comment
def lesson_exam_student_submit(lesson_id):  # comment
    """Сдача работы учеником (Проверочная)"""  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    if not _get_current_lesson_student(lesson):  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    tasks = get_sorted_assignments(lesson, 'exam')  # comment
    if not any(_is_task_editable_for_student(lesson, tasks, t) for t in tasks):
        flash('Работа уже сдана. Повторная сдача заблокирована.', 'warning')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    _, submitted_count = _submit_student_submissions(lesson, 'exam')  # comment
    if submitted_count <= 0:
        flash('Нет доступных заданий для сдачи.', 'warning')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    db.session.commit()  # comment
    flash('Работа сдана', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


def _assignment_view_route_name(assignment_type: str) -> str:
    """В комнате урока остаётся только классная работа; ДЗ и проверочная — через Задания."""
    at = (assignment_type or 'classwork').strip().lower()
    return 'lessons.lesson_classwork_view'


@lessons_bp.route('/lesson/<int:lesson_id>/task/<int:lesson_task_id>/student-submit', methods=['POST'])
@login_required
def lesson_task_student_submit(lesson_id, lesson_task_id):
    """Сдача конкретного задания учеником (опциональный режим per-task submit)."""
    lesson = Lesson.query.options(
        db.joinedload(Lesson.homework_tasks).joinedload(LessonTask.attempts)
    ).get_or_404(lesson_id)
    if not _get_current_lesson_student(lesson):
        flash('Доступ запрещен', 'danger')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))

    lesson_task = LessonTask.query.filter_by(lesson_id=lesson_id, lesson_task_id=lesson_task_id).first_or_404()
    assignment_type = (lesson_task.assignment_type or 'homework').strip().lower()
    back_route = _assignment_view_route_name(assignment_type)

    if assignment_type == 'classwork' and not lesson_task.is_visible_to_student:
        abort(403)

    if not _is_task_submit_enabled(lesson, assignment_type):
        flash('Сдача по заданиям отключена преподавателем.', 'warning')
        return redirect(url_for(back_route, lesson_id=lesson_id) + f"#task-{lesson_task_id}")

    tasks = get_sorted_assignments(lesson, assignment_type)
    if not _is_task_editable_for_student(lesson, tasks, lesson_task):
        flash('Лимит попыток для этого задания исчерпан.', 'warning')
        return redirect(url_for(back_route, lesson_id=lesson_id) + f"#task-{lesson_task_id}")

    field_name = f'submission_{lesson_task.lesson_task_id}'
    value = (request.form.get(field_name, '') or '').strip()
    if not value:
        flash('Введите ответ перед отправкой.', 'warning')
        return redirect(url_for(back_route, lesson_id=lesson_id) + f"#task-{lesson_task_id}")

    lesson_task.student_submission = value if value else None
    expected = (lesson_task.student_answer if lesson_task.student_answer else (lesson_task.task.answer if lesson_task.task and lesson_task.task.answer else '')) or ''

    if expected:
        lesson_task.submission_correct = normalize_answer_value(value) == normalize_answer_value(expected) and normalize_answer_value(expected) != ''
    else:
        lesson_task.submission_correct = None
    lesson_task.status = 'submitted'

    time_key = f'time_spent_{lesson_task.lesson_task_id}'
    if time_key in request.form:
        try:
            sec = int(request.form.get(time_key, 0) or 0)
            if 0 <= sec <= 86400:
                lesson_task.time_spent_sec = sec
        except (ValueError, TypeError):
            pass

    try:
        _record_lesson_task_attempt(lesson_task)
    except Exception as e:
        logger.warning(f"Could not record LessonTaskAttempt for {lesson_task.lesson_task_id}: {e}")

    if assignment_type == 'homework':
        lesson.homework_status = 'assigned_done'

    db.session.commit()
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, assignment_type, _lesson_room_task_payload(lesson_task), teacher_only=True)
    flash('Задание сдано', 'success')
    return redirect(url_for(back_route, lesson_id=lesson_id) + f"#task-{lesson_task_id}")

@lessons_bp.route('/lesson/<int:lesson_id>/homework-tasks/save', methods=['POST'])
@login_required
def lesson_homework_save(lesson_id):
    """Сохранение домашнего задания"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    homework_tasks = [ht for ht in lesson.homework_assignments]

    for hw_task in homework_tasks:
        answer_key = f'answer_{hw_task.lesson_task_id}'
        if answer_key in request.form:
            submitted_answer = request.form.get(answer_key).strip()
            hw_task.student_answer = submitted_answer if submitted_answer else None
        diff_key = f'difficulty_level_{hw_task.lesson_task_id}'
        if diff_key in request.form:
            v = request.form.get(diff_key, '').strip()
            if v == '':
                hw_task.difficulty_level = None
            else:
                try:
                    n = int(v)
                    if 1 <= n <= 3:
                        hw_task.difficulty_level = n
                except ValueError:
                    pass
    _apply_attempts_settings_from_form(lesson, homework_tasks, 'homework')

    if 'homework_result_percent' in request.form:  # comment
        percent_value = request.form.get('homework_result_percent', '').strip()  # comment
        if percent_value:  # comment
            try:  # comment
                percent_int = max(0, min(100, int(percent_value)))  # comment
                lesson.homework_result_percent = percent_int  # comment
            except ValueError:  # comment
                flash('Процент выполнения должен быть числом от 0 до 100', 'warning')  # comment
        else:  # comment
            lesson.homework_result_percent = None  # comment

    if 'homework_result_notes' in request.form:  # comment
        result_notes = request.form.get('homework_result_notes', '').strip()  # comment
        lesson.homework_result_notes = result_notes or None  # comment

    prev_status = lesson.homework_status
    if lesson.lesson_type == 'introductory':
        lesson.homework_status = 'not_assigned'
    elif lesson.homework_result_percent is not None or lesson.homework_result_notes:
        lesson.homework_status = 'assigned_done'
    elif homework_tasks:
        lesson.homework_status = 'assigned_not_done'
    else:
        lesson.homework_status = 'not_assigned'

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise

    if lesson.student and prev_status != 'assigned_not_done' and lesson.homework_status == 'assigned_not_done' and homework_tasks:
        task_ids = [t.task_id for t in homework_tasks]
        enqueue_assignment_notification(
            lesson=lesson,
            assignment_type='homework',
            task_ids=task_ids,
            link_url=url_for('lessons.lesson_homework_view', lesson_id=lesson.lesson_id),
        )
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.warning(f"Could not commit pending assignment notification (homework_save): {e}")
    
    audit_logger.log(
        action='save_homework',
        entity='Lesson',
        entity_id=lesson_id,
        status='success',
        metadata={
            'student_id': lesson.student_id,
            'student_name': lesson.student.name,
            'homework_status': lesson.homework_status,
            'homework_result_percent': lesson.homework_result_percent,
            'tasks_count': len(homework_tasks)
        }
    )
    
    flash('Данные по ДЗ сохранены!', 'success')
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, 'homework')
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))


@lessons_bp.route('/lesson/<int:lesson_id>/classwork-tasks/save', methods=['POST'])  # comment
@login_required  # comment
def lesson_classwork_save(lesson_id):  # comment
    """Сохранение ключей/комментариев для классной работы (преподаватель)"""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    tasks = get_sorted_assignments(lesson, 'classwork')  # comment
    for t in tasks:  # comment
        answer_key = f'answer_{t.lesson_task_id}'  # comment
        if answer_key in request.form:  # comment
            v = request.form.get(answer_key, '').strip()  # comment
            t.student_answer = v or None  # comment
        comment_key = f'teacher_comment_{t.lesson_task_id}'  # comment
        if comment_key in request.form:  # comment
            c = request.form.get(comment_key, '').strip()  # comment
            t.teacher_comment = c or None  # comment
        status_key = f'status_{t.lesson_task_id}'  # comment
        if status_key in request.form:  # comment
            s = (request.form.get(status_key, '') or '').strip().lower()  # comment
            if s in ('pending', 'submitted', 'graded', 'returned'):  # comment
                t.status = s  # comment
        diff_key = f'difficulty_level_{t.lesson_task_id}'  # comment
        if diff_key in request.form:  # comment
            v = request.form.get(diff_key, '').strip()  # comment
            if v == '':  # comment
                t.difficulty_level = None  # comment
            else:  # comment
                try:  # comment
                    n = int(v)  # comment
                    if 1 <= n <= 3:  # comment
                        t.difficulty_level = n  # comment
                except ValueError:  # comment
                    pass  # comment
    _apply_attempts_settings_from_form(lesson, tasks, 'classwork')
    try:  # comment
        db.session.commit()  # comment
        from app.lessons.lesson_socket import emit_lesson_tasks_updated
        emit_lesson_tasks_updated(lesson_id, 'classwork')
    except Exception:  # comment
        db.session.rollback()  # comment
        raise  # comment
    flash('Данные сохранены!', 'success')  # comment
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/exam-tasks/save', methods=['POST'])  # comment
@login_required  # comment
def lesson_exam_save(lesson_id):  # comment
    """Сохранение ключей/комментариев для проверочной (преподаватель)"""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)  # comment
    tasks = get_sorted_assignments(lesson, 'exam')  # comment
    for t in tasks:  # comment
        answer_key = f'answer_{t.lesson_task_id}'  # comment
        if answer_key in request.form:  # comment
            v = request.form.get(answer_key, '').strip()  # comment
            t.student_answer = v or None  # comment
        comment_key = f'teacher_comment_{t.lesson_task_id}'  # comment
        if comment_key in request.form:  # comment
            c = request.form.get(comment_key, '').strip()  # comment
            t.teacher_comment = c or None  # comment
        status_key = f'status_{t.lesson_task_id}'  # comment
        if status_key in request.form:  # comment
            s = (request.form.get(status_key, '') or '').strip().lower()  # comment
            if s in ('pending', 'submitted', 'graded', 'returned'):  # comment
                t.status = s  # comment
        diff_key = f'difficulty_level_{t.lesson_task_id}'  # comment
        if diff_key in request.form:  # comment
            v = request.form.get(diff_key, '').strip()  # comment
            if v == '':  # comment
                t.difficulty_level = None  # comment
            else:  # comment
                try:  # comment
                    n = int(v)  # comment
                    if 1 <= n <= 3:  # comment
                        t.difficulty_level = n  # comment
                except ValueError:  # comment
                    pass  # comment
    _apply_attempts_settings_from_form(lesson, tasks, 'exam')
    try:  # comment
        db.session.commit()  # comment
    except Exception:  # comment
        db.session.rollback()  # comment
        raise  # comment
    flash('Данные сохранены!', 'success')  # comment
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, 'exam')
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/task/<int:lesson_task_id>/set-status', methods=['POST'])
@login_required
def lesson_task_set_status(lesson_id, lesson_task_id):
    """Установка статуса задания (правильно/неправильно/не решено)"""
    if current_user.is_student() or current_user.is_parent():  # comment
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    lesson_task = LessonTask.query.filter_by(
        lesson_task_id=lesson_task_id,
        lesson_id=lesson_id
    ).first_or_404()
    
    status = request.json.get('status') if request.is_json else request.form.get('status')
    
    if status == 'correct':
        lesson_task.submission_correct = True
    elif status == 'incorrect':
        lesson_task.submission_correct = False
    elif status == 'none' or status is None:
        lesson_task.submission_correct = None
    else:
        return jsonify({'success': False, 'error': 'Неверный статус'}), 400
    
    try:
        db.session.commit()
        from app.lessons.lesson_socket import emit_lesson_tasks_updated
        emit_lesson_tasks_updated(lesson_id, lesson_task.assignment_type or 'classwork')
        
        audit_logger.log(
            action='set_task_status',
            entity='LessonTask',
            entity_id=lesson_task_id,
            status='success',
            metadata={
                'lesson_id': lesson_id,
                'student_id': lesson.student_id,
                'task_status': status,
                'task_number': lesson_task.task.task_number if lesson_task.task else None
            }
        )
        
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({
                'success': True,
                'status': status,
                'submission_correct': lesson_task.submission_correct
            })
        
        flash('Статус задания обновлен!', 'success')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error setting task status: {e}", exc_info=True)
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.is_json:
            return jsonify({'success': False, 'error': 'Ошибка при сохранении статуса'}), 500
        flash('Ошибка при сохранении статуса.', 'error')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))


@lessons_bp.route('/lesson/<int:lesson_id>/task/<int:lesson_task_id>/teacher-feedback/save', methods=['POST'])  # comment
@login_required  # comment
def lesson_task_teacher_feedback_save(lesson_id, lesson_task_id):  # comment
    """Сохранение преподавательской проверки (комментарий/статус/ключ/оценка)"""  # comment
    if current_user.is_student() or current_user.is_parent():  # comment
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403  # comment
    lesson_task = LessonTask.query.filter_by(lesson_id=lesson_id, lesson_task_id=lesson_task_id).first_or_404()  # comment
    data = request.get_json(silent=True) or {}  # comment
    teacher_comment = (data.get('teacher_comment') or '').strip()  # comment
    answer_key = (data.get('answer_key') or '').strip()  # comment
    status = (data.get('status') or '').strip().lower()  # comment
    if 'answer_key' in data:  # comment
        lesson_task.student_answer = answer_key or None  # comment
    lesson_task.teacher_comment = teacher_comment or None  # comment
    if status in ('pending', 'submitted', 'graded', 'returned'):  # comment
        lesson_task.status = status  # comment
    if 'submission_correct' in data:  # comment
        lesson_task.submission_correct = data.get('submission_correct', None)  # comment
    if 'difficulty_level' in data:  # comment
        v = data.get('difficulty_level')
        if isinstance(v, str) and v.strip() == '':
            lesson_task.difficulty_level = None
        elif v is None:
            lesson_task.difficulty_level = None
        elif isinstance(v, (int, float)) and 1 <= int(v) <= 3:
            lesson_task.difficulty_level = int(v)
    try:  # comment
        db.session.commit()  # comment
        from app.lessons.lesson_socket import emit_lesson_tasks_updated
        emit_lesson_tasks_updated(lesson_id, lesson_task.assignment_type or 'classwork')
    except Exception as e:  # comment
        db.session.rollback()  # comment
        logger.error(f"Failed to save teacher feedback: {e}", exc_info=True)  # comment
        return jsonify({'success': False, 'error': 'Ошибка сохранения'}), 500  # comment

    if status == 'graded' and lesson_task.task_id:
        try:
            student = getattr(lesson_task.lesson, 'student', None) if lesson_task.lesson else None
            user_id = getattr(student, 'user_id', None) if student else None
            if user_id:
                from app.analytics import AnalyticsEngine
                AnalyticsEngine.process_submission(
                    user_id=int(user_id),
                    task_id=lesson_task.task_id,
                    is_correct=bool(lesson_task.submission_correct) if lesson_task.submission_correct is not None else False,
                    time_spent_sec=lesson_task.time_spent_sec,
                    difficulty_level_override=lesson_task.difficulty_level,
                    attempt_no=max(1, len(getattr(lesson_task, 'attempts', []) or [])),
                    mode='homework_manual',
                )
                db.session.commit()
        except Exception as anal_err:
            logger.warning("Analytics process_submission (lesson_task graded) failed: %s", anal_err)
            db.session.rollback()

    try:
        if lesson_task.lesson and lesson_task.lesson.student and status in ('graded', 'returned'):
            if status == 'graded':
                title = 'Задание проверено'
                kind = 'lesson_task_graded'
            else:
                title = 'Задание возвращено на доработку'
                kind = 'lesson_task_returned'
            notify_student_and_parents(
                lesson_task.lesson.student,
                kind=kind,
                title=title,
                body=(teacher_comment or '').strip() or None,
                link_url=url_for('lessons.lesson_classwork_view', lesson_id=lesson_id) + f"#task-{lesson_task.lesson_task_id}",
                meta={'lesson_id': lesson_id, 'lesson_task_id': lesson_task.lesson_task_id, 'status': status},
            )
            db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.warning(f"Failed to notify about lesson task status change: {e}")
    return jsonify({  # comment
        'success': True,  # comment
        'lesson_task_id': lesson_task.lesson_task_id,  # comment
        'status': (lesson_task.status or 'pending'),  # comment
        'teacher_comment': lesson_task.teacher_comment or '',  # comment
        'answer_key': lesson_task.student_answer or '',  # comment
        'submission_correct': lesson_task.submission_correct,  # comment
        'difficulty_level': lesson_task.difficulty_level,  # comment
    })  # comment


@lessons_bp.route('/lesson/<int:lesson_id>/messages')
@login_required
def lesson_messages_list(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)

    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        if current_user.is_student():
            if not _get_current_lesson_student(lesson):
                return jsonify({'success': False, 'error': 'Forbidden'}), 403
        elif current_user.is_parent():
            if not can_user_access_student(current_user, student_platform_id=lesson.student_id):
                return jsonify({'success': False, 'error': 'Forbidden'}), 403
        else:
            accessible_student_ids = _resolve_accessible_student_ids(scope)
            if lesson.student_id not in accessible_student_ids:
                return jsonify({'success': False, 'error': 'Forbidden'}), 403

    msgs = (
        LessonMessage.query
        .options(db.joinedload(LessonMessage.author))
        .filter_by(lesson_id=lesson.lesson_id)
        .order_by(LessonMessage.created_at.desc(), LessonMessage.message_id.desc())
        .limit(300)
        .all()
    )
    return jsonify({
        'success': True,
        'messages': [
            {
                'id': m.message_id,
                'author_user_id': m.author_user_id,
                'author_name': m.author.username if m.author else 'Участник',
                'body': m.body,
                'created_at': m.created_at.isoformat() if m.created_at else None,
            }
            for m in reversed(msgs)
        ]
    })


@lessons_bp.route('/lesson/<int:lesson_id>/messages/send', methods=['POST'])
@login_required
def lesson_messages_send(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    if current_user.is_parent():
        return jsonify({'success': False, 'error': 'Родитель не может писать в диалог.'}), 403

    data = request.get_json(silent=True) if request.is_json else None
    body = (data.get('body') if isinstance(data, dict) else None) if request.is_json else request.form.get('body')
    body = (body or '').strip()
    if not body:
        return jsonify({'success': False, 'error': 'Пустое сообщение'}), 400
    if len(body) > 4000:
        return jsonify({'success': False, 'error': 'Слишком длинное сообщение'}), 400

    if current_user.is_student():
        if not _get_current_lesson_student(lesson):
            return jsonify({'success': False, 'error': 'Forbidden'}), 403
    else:
        scope = get_user_scope(current_user)
        if not scope.get('can_see_all'):
            accessible_student_ids = _resolve_accessible_student_ids(scope)
            if lesson.student_id not in accessible_student_ids:
                return jsonify({'success': False, 'error': 'Forbidden'}), 403

    try:
        from datetime import timedelta
        now_dt = moscow_now().replace(tzinfo=None)
        cutoff = now_dt - timedelta(seconds=4)
        prev = (
            LessonMessage.query
            .filter(
                LessonMessage.lesson_id == lesson.lesson_id,
                LessonMessage.author_user_id == current_user.id,
                LessonMessage.body == body,
                LessonMessage.created_at >= cutoff,
            )
            .order_by(LessonMessage.created_at.desc(), LessonMessage.message_id.desc())
            .first()
        )
        if prev:
            return jsonify({'success': True, 'message_id': prev.message_id, 'deduped': True})
    except Exception:
        pass

    msg = LessonMessage(lesson_id=lesson.lesson_id, author_user_id=current_user.id, body=body)
    db.session.add(msg)

    try:
        if not current_user.is_student():
            notify_student_and_parents(
                lesson.student,
                kind='lesson_comment',
                title='Новый комментарий по уроку',
                body=body,
                link_url=url_for('lessons.lesson_interactive_room', lesson_id=lesson.lesson_id),
                meta={'lesson_id': lesson.lesson_id},
            )
    except Exception as e:
        logger.warning(f"Failed to enqueue notification for lesson message: {e}")

    db.session.commit()

    if current_user.is_student() and lesson.student:
        try:
            from app.utils.achievement_service import grant_achievement
            grant_achievement(lesson.student, 'lesson_chat_active', commit=True)
        except Exception:
            pass

    try:
        from app.lessons.lesson_socket import emit_lesson_message_new
        created_at = getattr(msg, 'created_at', None)
        emit_lesson_message_new(lesson.lesson_id, {
            'id': msg.message_id,
            'author_user_id': current_user.id,
            'author_name': current_user.username or 'Участник',
            'body': body,
            'created_at': created_at.isoformat() if created_at else None,
        })
    except Exception as e:
        logger.warning("emit_lesson_message_new: %s", e)

    try:
        audit_logger.log(
            action='lesson_message_send',
            entity='Lesson',
            entity_id=lesson.lesson_id,
            status='success',
            metadata={
                'message_id': msg.message_id,
                'author_user_id': current_user.id,
                'student_id': lesson.student_id,
                'body_len': len(body),
            },
        )
    except Exception:
        pass
    return jsonify({'success': True, 'message_id': msg.message_id})

@lessons_bp.route('/lesson/<int:lesson_id>/homework-auto-check', methods=['POST'])
@login_required
def lesson_homework_auto_check(lesson_id):
    """Автопроверка домашнего задания"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    result = perform_auto_check(lesson, 'homework')
    
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        if isinstance(result[0], dict) and 'error' in result[0]:
            return jsonify({'success': False, 'error': result[0]['error'], 'category': result[0].get('category', 'error')}), 400
        if result[0] is None:
            return jsonify({'success': False, 'error': 'Ошибка при выполнении автопроверки'}), 400
        
        correct_count, incorrect_count, percent, total_tasks = result

        lesson.homework_result_percent = percent
        summary = f"Автопроверка {moscow_now().strftime('%d.%m.%Y %H:%M')}: {correct_count}/{total_tasks} верных ({percent}%)."
        if lesson.homework_result_notes:
            lesson.homework_result_notes = lesson.homework_result_notes + "\n" + summary
        else:
            lesson.homework_result_notes = summary

        if lesson.lesson_type == 'introductory' or total_tasks == 0:
            lesson.homework_status = 'not_assigned'
        else:
            lesson.homework_status = 'assigned_done' if correct_count == total_tasks else 'assigned_not_done'

        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        
        audit_logger.log(
            action='auto_check_homework',
            entity='Lesson',
            entity_id=lesson_id,
            status='success',
            metadata={
                'student_id': lesson.student_id,
                'student_name': lesson.student.name,
                'correct_count': correct_count,
                'total_tasks': total_tasks,
                'percent': percent
            }
        )
        
        message = f'Автопроверка завершена: {correct_count}/{total_tasks} верных ({percent}%).'
        return jsonify({
            'success': True,
            'message': message,
            'correct_count': correct_count,
            'total_tasks': total_tasks,
            'percent': percent
        })
    
    if isinstance(result[0], dict) and 'error' in result[0]:
        flash(result[0]['error'], result[0].get('category', 'error'))
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    
    if result[0] is None:
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    
    correct_count, incorrect_count, percent, total_tasks = result

    lesson.homework_result_percent = percent
    summary = f"Автопроверка {moscow_now().strftime('%d.%m.%Y %H:%M')}: {correct_count}/{total_tasks} верных ({percent}%)."
    if lesson.homework_result_notes:
        lesson.homework_result_notes = lesson.homework_result_notes + "\n" + summary
    else:
        lesson.homework_result_notes = summary

    if lesson.lesson_type == 'introductory' or total_tasks == 0:
        lesson.homework_status = 'not_assigned'
    else:
        lesson.homework_status = 'assigned_done' if correct_count == total_tasks else 'assigned_not_done'

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise
    
    audit_logger.log(
        action='auto_check_homework',
        entity='Lesson',
        entity_id=lesson_id,
        status='success',
        metadata={
            'student_id': lesson.student_id,
            'student_name': lesson.student.name,
            'correct_count': correct_count,
            'total_tasks': total_tasks,
            'percent': percent
        }
    )
    
    flash(f'Автопроверка завершена: {correct_count}/{total_tasks} верных ({percent}%).', 'success')
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))

@lessons_bp.route('/lesson/<int:lesson_id>/classwork-auto-check', methods=['POST'])
@login_required
def lesson_classwork_auto_check(lesson_id):
    """Автопроверка классной работы"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    result = perform_auto_check(lesson, 'classwork')
    
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        if result[0] is None:
            return jsonify({'success': False, 'error': 'Ошибка при выполнении автопроверки'}), 400
        
        correct_count, incorrect_count, percent, total_tasks = result
        
        summary = f"Автопроверка классной работы {moscow_now().strftime('%d.%m.%Y %H:%M')}: {correct_count}/{total_tasks} верных ({percent}%)."
        if lesson.notes:
            lesson.notes = lesson.notes + "\n" + summary
        else:
            lesson.notes = summary
        
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        
        audit_logger.log(
            action='auto_check_classwork',
            entity='Lesson',
            entity_id=lesson_id,
            status='success',
            metadata={
                'student_id': lesson.student_id,
                'student_name': lesson.student.name,
                'correct_count': correct_count,
                'total_tasks': total_tasks,
                'percent': percent
            }
        )
        
        message = f'Автопроверка завершена: {correct_count}/{total_tasks} верных ({percent}%).'
        return jsonify({
            'success': True,
            'message': message,
            'correct_count': correct_count,
            'total_tasks': total_tasks,
            'percent': percent
        })
    
    if isinstance(result[0], dict) and 'error' in result[0]:
        flash(result[0]['error'], result[0].get('category', 'error'))
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    
    if result[0] is None:
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    
    correct_count, incorrect_count, percent, total_tasks = result
    
    summary = f"Автопроверка классной работы {moscow_now().strftime('%d.%m.%Y %H:%M')}: {correct_count}/{total_tasks} верных ({percent}%)."
    if lesson.notes:
        lesson.notes = lesson.notes + "\n" + summary
    else:
        lesson.notes = summary
    
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise
    
    audit_logger.log(
        action='auto_check_classwork',
        entity='Lesson',
        entity_id=lesson_id,
        status='success',
        metadata={
            'student_id': lesson.student_id,
            'student_name': lesson.student.name,
            'correct_count': correct_count,
            'total_tasks': total_tasks,
            'percent': percent
        }
    )
    
    flash(f'Автопроверка завершена: {correct_count}/{total_tasks} верных ({percent}%).', 'success')
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))

@lessons_bp.route('/lesson/<int:lesson_id>/exam-auto-check', methods=['POST'])
@login_required
def lesson_exam_auto_check(lesson_id):
    """Автопроверка проверочной работы"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    result = perform_auto_check(lesson, 'exam')
    
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        if result[0] is None:
            return jsonify({'success': False, 'error': 'Ошибка при выполнении автопроверки'}), 400
        
        correct_count, incorrect_count, percent, total_tasks = result
        
        summary = f"Автопроверка проверочной {moscow_now().strftime('%d.%m.%Y %H:%M')}: {correct_count}/{total_tasks} верных ({percent}%). Вес ×2."
        if lesson.notes:
            lesson.notes = lesson.notes + "\n" + summary
        else:
            lesson.notes = summary
        
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        
        audit_logger.log(
            action='auto_check_exam',
            entity='Lesson',
            entity_id=lesson_id,
            status='success',
            metadata={
                'student_id': lesson.student_id,
                'student_name': lesson.student.name,
                'correct_count': correct_count,
                'total_tasks': total_tasks,
                'percent': percent,
                'weight': 2
            }
        )
        
        message = f'Автопроверка завершена: {correct_count}/{total_tasks} верных ({percent}%). Учтено с весом ×2.'
        return jsonify({
            'success': True,
            'message': message,
            'correct_count': correct_count,
            'total_tasks': total_tasks,
            'percent': percent
        })
    
    if isinstance(result[0], dict) and 'error' in result[0]:
        flash(result[0]['error'], result[0].get('category', 'error'))
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    
    if result[0] is None:
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    
    correct_count, incorrect_count, percent, total_tasks = result
    
    summary = f"Автопроверка проверочной {moscow_now().strftime('%d.%m.%Y %H:%M')}: {correct_count}/{total_tasks} верных ({percent}%). Вес ×2."
    if lesson.notes:
        lesson.notes = lesson.notes + "\n" + summary
    else:
        lesson.notes = summary
    
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise
    
    audit_logger.log(
        action='auto_check_exam',
        entity='Lesson',
        entity_id=lesson_id,
        status='success',
        metadata={
            'student_id': lesson.student_id,
            'student_name': lesson.student.name,
            'correct_count': correct_count,
            'total_tasks': total_tasks,
            'percent': percent,
            'weight': 2
        }
    )
    
    flash(f'Автопроверка завершена: {correct_count}/{total_tasks} верных ({percent}%). Учтено с весом ×2.', 'success')
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))

@lessons_bp.route('/lesson/<int:lesson_id>/homework-tasks/<int:lesson_task_id>/delete', methods=['POST'])
@login_required
def lesson_homework_delete_task(lesson_id, lesson_task_id):
    """Удаление задания из урока"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    lesson_task = LessonTask.query.get_or_404(lesson_task_id)
    assignment_type = request.args.get('assignment_type', 'homework')

    if lesson_task.lesson_id != lesson_id:
        flash('Ошибка: задание не принадлежит этому уроку', 'danger')
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))

    task_id = lesson_task.task_id
    
    db.session.delete(lesson_task)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise
    
    audit_logger.log(
        action='delete_homework_task',
        entity='LessonTask',
        entity_id=lesson_task_id,
        status='success',
        metadata={
            'lesson_id': lesson_id,
            'task_id': task_id,
            'assignment_type': assignment_type,
            'student_id': lesson.student_id,
            'student_name': lesson.student.name if lesson.student else None
        }
    )
    
    flash('Задание удалено', 'success')

    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, assignment_type or 'homework')

    if assignment_type == 'classwork':
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))
    return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))

@lessons_bp.route('/lesson/<int:lesson_id>/homework-not-assigned', methods=['POST'])
@login_required
def lesson_homework_not_assigned(lesson_id):
    """Отметка домашнего задания как не заданного"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.get_or_404(lesson_id)
    for hw_task in lesson.homework_assignments:
        db.session.delete(hw_task)
    lesson.homework_status = 'not_assigned'
    lesson.homework = None
    lesson.homework_result_percent = None
    lesson.homework_result_notes = None
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, 'homework')
    flash('Домашнее задание отмечено как «не задано».', 'info')
    return redirect(url_for('students.student_profile', student_id=lesson.student_id))

@lessons_bp.route('/lesson/<int:lesson_id>/homework-export-md')
@login_required
def lesson_homework_export_md(lesson_id):
    """Экспорт домашнего задания в Markdown"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope)
        if lesson.student_id not in accessible_student_ids:
            flash('Доступ запрещен', 'danger')
            return redirect(url_for('main.dashboard'))
    from app.lessons.export import lesson_export_md
    return lesson_export_md(lesson_id, 'homework')

@lessons_bp.route('/lesson/<int:lesson_id>/classwork-export-md')
@login_required
def lesson_classwork_export_md(lesson_id):
    """Экспорт классной работы в Markdown"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope)
        if lesson.student_id not in accessible_student_ids:
            flash('Доступ запрещен', 'danger')
            return redirect(url_for('main.dashboard'))
    from app.lessons.export import lesson_export_md
    return lesson_export_md(lesson_id, 'classwork')

@lessons_bp.route('/lesson/<int:lesson_id>/exam-export-md')
@login_required
def lesson_exam_export_md(lesson_id):
    """Экспорт проверочной работы в Markdown"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен', 'danger')  # comment
        return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson_id))  # comment
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    scope = get_user_scope(current_user)
    if not scope.get('can_see_all'):
        accessible_student_ids = _resolve_accessible_student_ids(scope)
        if lesson.student_id not in accessible_student_ids:
            flash('Доступ запрещен', 'danger')
            return redirect(url_for('main.dashboard'))
    from app.lessons.export import lesson_export_md
    return lesson_export_md(lesson_id, 'exam')

@lessons_bp.route('/lesson/<int:lesson_id>/manual-create', methods=['GET', 'POST'])
@login_required
def lesson_manual_create(lesson_id):
    """Ручное создание заданий"""
    if current_user.is_student() or current_user.is_parent():  # comment
        flash('Доступ запрещен.', 'danger')  # comment
        return redirect(url_for('main.dashboard'))  # comment
        
    lesson = Lesson.query.get_or_404(lesson_id)
    assignment_type = request.args.get('type', 'homework')
    
    if request.method == 'POST':
        try:
            data = request.get_json()
            tasks_data = data.get('tasks', [])

            try:  # Пытаемся выровнять sequence превентивно (без падения, если не Postgres)
                db_url = current_app.config.get('SQLALCHEMY_DATABASE_URI', '')  # Берём URI базы
                is_pg = ('postgresql' in db_url) or ('postgres' in db_url)  # Проверяем, что это Postgres
                if is_pg:  # Выполняем только для Postgres
                    db.session.execute(text('SELECT setval(pg_get_serial_sequence(\'"Tasks"\', \'task_id\'), COALESCE((SELECT MAX("task_id") FROM "Tasks"), 0), true)'))  # Выравниваем sequence Tasks.task_id
                    db.session.commit()  # Коммитим фиксацию sequence
            except Exception:  # Если не удалось/не нужно — продолжаем без блокировки
                db.session.rollback()  # Откатываем на всякий случай
            
            count = 0
            created_task_ids = []
            for task_data in tasks_data:
                course_id = lesson.exam_course_id
                raw_cid = task_data.get('course_id') or task_data.get('exam_course_id')
                if raw_cid not in (None, ''):
                    try:
                        course_id = int(raw_cid)
                    except (TypeError, ValueError):
                        pass
                starter = (task_data.get('starter_code') or '').strip() or None
                sol_text = (task_data.get('solution') or '').strip()
                new_task = Tasks(
                    course_id=course_id,
                    task_number=int(task_data.get('number', 1)),
                    content_html=f'<div class="task-text">{task_data.get("content", "")}</div>',
                    answer=task_data.get('answer', '') or '',
                    site_task_id=f'manual:{uuid.uuid4()}',
                    source_url=None,
                    bank_origin='manual',
                    starter_code=starter,
                )
                db.session.add(new_task)
                db.session.flush()
                if sol_text:
                    db.session.add(TaskSolution(
                        task_id=new_task.task_id,
                        solution_text=sol_text,
                        source='manual',
                        needs_manual_review=False,
                    ))
                created_task_ids.append(new_task.task_id)

                lesson_task = LessonTask(
                    lesson_id=lesson.lesson_id,
                    task_id=new_task.task_id,
                    assignment_type=assignment_type
                )
                db.session.add(lesson_task)
                count += 1
                
            db.session.commit()

            if count > 0 and lesson.student:
                atype = (assignment_type or 'homework').strip().lower()
                link_url = url_for(
                    'lessons.lesson_homework_view' if atype == 'homework' else (
                        'lessons.lesson_classwork_view' if atype == 'classwork' else 'lessons.lesson_exam_view'
                    ),
                    lesson_id=lesson.lesson_id
                )
                enqueue_assignment_notification(
                    lesson=lesson,
                    assignment_type=atype,
                    task_ids=created_task_ids,
                    link_url=link_url,
                )
                try:
                    db.session.commit()
                except Exception as e:
                    db.session.rollback()
                    logger.warning(f"Could not commit pending assignment notification (manual tasks): {e}")
            
            audit_logger.log(
                action='create_manual_tasks',
                entity='Lesson',
                entity_id=lesson_id,
                status='success',
                metadata={
                    'count': count,
                    'assignment_type': assignment_type
                }
            )
            
            if count > 0:
                from app.lessons.lesson_socket import emit_lesson_tasks_updated
                emit_lesson_tasks_updated(lesson.lesson_id, assignment_type or 'homework')

            return jsonify({'success': True, 'count': count})
        except Exception as e:
            db.session.rollback()
            logger.error(f"Error creating manual tasks: {e}", exc_info=True)
            return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

    return render_template('lesson_manual_create.html', lesson=lesson, assignment_type=assignment_type, task_numbers=get_task_numbers(None))


@lessons_bp.route('/lesson/<int:lesson_id>/search-tasks', methods=['GET'])
@login_required
def lesson_room_search_tasks(lesson_id: int):
    """Поиск заданий из банка для быстрого добавления в урок."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    query_text = (request.args.get('q') or '').strip()
    raw_num = request.args.get('number')
    raw_course = request.args.get('course_id')
    raw_diff = request.args.get('difficulty')
    raw_cat = request.args.get('bank_category')
    raw_page = request.args.get('page')
    raw_per_page = request.args.get('per_page')

    try:
        page = max(1, int(raw_page or 1))
    except (ValueError, TypeError):
        page = 1

    try:
        per_page = min(100, max(6, int(raw_per_page or 24)))
    except (ValueError, TypeError):
        per_page = 24

    q = Tasks.query.filter(getattr(Tasks, 'is_active', True) == True)

    if raw_cat and raw_cat != 'all':
        q = q.filter(Tasks.bank_category == raw_cat)

    if raw_course and raw_course != 'all':
        try:
            cid = int(raw_course)
            q = q.filter(Tasks.course_id == cid)
        except (ValueError, TypeError):
            pass

    if raw_diff and raw_diff != 'all':
        try:
            diff_level = int(raw_diff)
            q = q.filter(Tasks.difficulty_level == diff_level)
        except (ValueError, TypeError):
            pass

    if raw_num:
        try:
            task_num = int(raw_num)
            q = q.filter(Tasks.task_number == task_num)
        except (ValueError, TypeError):
            pass

    if query_text:
        term = f'%{query_text}%'
        search_clauses = [Tasks.content_html.ilike(term)]
        for attr in ('title', 'source', 'author'):
            if hasattr(Tasks, attr):
                search_clauses.append(getattr(Tasks, attr).ilike(term))
        q = q.filter(or_(*search_clauses))

    import math
    total = q.count()
    pages = max(1, math.ceil(total / per_page))
    if page > pages:
        page = pages

    tasks = q.order_by(Tasks.course_id.asc(), Tasks.task_number.asc(), Tasks.task_id.desc()).offset((page - 1) * per_page).limit(per_page).all()
    task_ids = [task.task_id for task in tasks]
    task_history = {}
    if lesson.student_id and task_ids:
        from app.models import StudentTaskSeen
        from app.task_bank.exposure import exposure_state_for_row
        for row in StudentTaskSeen.query.filter(StudentTaskSeen.student_id == lesson.student_id, StudentTaskSeen.task_id.in_(task_ids)).all():
            task_history[row.task_id] = {'source': row.source or 'Ранее выдано',
                                         'date': row.last_seen_at.isoformat() if row.last_seen_at else None,
                                         'blocked': exposure_state_for_row(row)['blocked']}
        homework_rows = (db.session.query(AssignmentTask.task_id, Submission.assigned_at)
                         .join(Submission, Submission.assignment_id == AssignmentTask.assignment_id)
                         .join(Assignment, Assignment.assignment_id == AssignmentTask.assignment_id)
                         .filter(Submission.student_id == lesson.student_id, Assignment.is_active.is_(True),
                                 Assignment.assignment_type == 'homework', AssignmentTask.task_id.in_(task_ids),
                                 Submission.status != 'REVOKED').all())
        for task_id_used, assigned_at in homework_rows:
            task_history[task_id_used] = {'source': 'Домашняя работа',
                                          'date': assigned_at.isoformat() if assigned_at else None, 'blocked': True}
        lesson_rows = (db.session.query(LessonTask.task_id, LessonTask.lesson_id, Lesson.lesson_date)
                       .join(Lesson, Lesson.lesson_id == LessonTask.lesson_id)
                       .filter(Lesson.student_id == lesson.student_id, LessonTask.task_id.in_(task_ids),
                               LessonTask.is_visible_to_student.is_(True)).all())
        for task_id_used, used_lesson_id, lesson_date in lesson_rows:
            task_history[task_id_used] = {'source': 'Текущий урок' if used_lesson_id == lesson_id else 'Прошлый урок',
                                          'date': lesson_date.isoformat() if lesson_date else None, 'blocked': True}

    def _parse_files(raw_files):
        if not raw_files:
            return []
        if isinstance(raw_files, list):
            return raw_files
        try:
            import json
            data = json.loads(raw_files)
            if isinstance(data, list):
                res = []
                for item in data:
                    if isinstance(item, dict):
                        res.append({
                            'name': item.get('name') or item.get('filename') or 'файл',
                            'url': item.get('url') or item.get('path') or '',
                        })
                    elif isinstance(item, str):
                        u = item if item.startswith('/') or item.startswith('http') else f'/static/uploads/{item}'
                        res.append({'name': item.split('/')[-1], 'url': u})
                return res
        except Exception:
            pass
        return [{'name': f.strip().split('/')[-1], 'url': f.strip() if f.strip().startswith('/') or f.strip().startswith('http') else f'/static/uploads/{f.strip()}'} for f in str(raw_files).split(',') if f.strip()]

    def _render_task_preview(t):
        raw = _task_room_description(t)
        if not raw:
            return ''
        if '```' in raw:
            try:
                import markdown
                return markdown.markdown(raw, extensions=['fenced_code', 'tables'])
            except Exception:
                pass
        return raw

    courses = []
    course_map = {}
    try:
        active_courses = Course.query.filter_by(is_active=True).order_by(Course.title.asc()).all()
        for c in active_courses:
            courses.append({'id': c.id, 'course_id': c.id, 'title': c.title, 'slug': c.slug})
            course_map[c.id] = c.title
    except Exception:
        pass

    category_labels = {
        'exam': 'Банк ЕГЭ / ОГЭ',
        'python_practice': 'Практикум Python',
    }
    categories = []
    try:
        cat_rows = db.session.query(Tasks.bank_category).filter(Tasks.bank_category != None).distinct().all()
        for (cat_val,) in cat_rows:
            if cat_val:
                categories.append({
                    'id': cat_val,
                    'title': category_labels.get(cat_val, cat_val.replace('_', ' ').capitalize())
                })
    except Exception:
        pass

    results = []
    for t in tasks:
        clean_text = re.sub(r'<[^>]+>', ' ', t.content_html or '')
        clean_text = ' '.join(clean_text.split())[:180]
        results.append({
            'task_id': t.task_id,
            'task_number': t.task_number,
            'title': _task_display_title(
                t,
                f'Задание №{t.task_number}' if t.task_number else f'Задание #{t.task_id}',
            ),
            'site_task_id': t.site_task_id or f'№{t.task_id}',
            'snippet': clean_text or 'Без описания',
            'content_html': _render_task_preview(t),
            'answer': t.answer or '',
            'difficulty_level': t.difficulty_level or 2,
            'course_id': t.course_id,
            'course_name': course_map.get(t.course_id, 'Банк заданий'),
            'bank_category': t.bank_category,
            'attached_files': _parse_files(t.attached_files),
            'usage': task_history.get(t.task_id),
        })

    return jsonify({
        'success': True,
        'tasks': results,
        'total': total,
        'page': page,
        'pages': pages,
        'per_page': per_page,
        'courses': courses,
        'categories': categories,
    })


@lessons_bp.route('/lesson/<int:lesson_id>/quick-add-task', methods=['POST'])
@login_required
def lesson_room_quick_add_task(lesson_id: int):
    """Быстрое добавление задания в индивидуальный урок (из банка или создание нового)."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Добавлять задания может только преподаватель'}), 403

    payload = request.get_json(silent=True) or {}
    task_id = payload.get('task_id')
    assignment_type = str(payload.get('assignment_type') or 'classwork').strip().casefold()
    if assignment_type not in {'classwork', 'homework'}:
        return jsonify({'success': False, 'error': 'Тип задания должен быть классной или домашней работой'}), 400
    selection_id = str(payload.get('course_criterion_selection') or '').strip()
    binding_option = None
    if selection_id:
        from app.ai_lab.course_adapter import synthetic_lesson_task_binding_options
        binding_option = next((item for item in synthetic_lesson_task_binding_options(
            lesson.lesson_id, int(current_user.id)
        ) if item['selection_id'] == selection_id), None)
        if not binding_option:
            return jsonify({'success': False, 'error': 'Связь с критерием недоступна для этого safe-mode урока'}), 400
        if task_id:
            return jsonify({'success': False, 'error': 'Существующее задание нельзя перепривязать; создайте новую версию задания'}), 400
    manual_title = ''

    if not task_id:
        # Ручное создание нового задания на лету
        content = str(payload.get('content') or '').strip()
        if not content:
            return jsonify({'success': False, 'error': 'Условие задания не может быть пустым'}), 400
        try:
            task_number = int(payload.get('task_number') or 1)
        except (ValueError, TypeError):
            task_number = 1
        answer = str(payload.get('answer') or '').strip()
        if binding_option and not answer:
            return jsonify({'success': False, 'error': 'Для задания, связанного с критерием, укажите проверяемый ответ'}), 400
        starter_code = str(payload.get('starter_code') or '').strip()
        manual_title = str(payload.get('title') or '').strip()[:180]
        prepared_content = prepare_task_content_html(content)
        if manual_title:
            prepared_content = f'<h4 class="task-title">{html_escape(manual_title)}</h4>{prepared_content}'
        content_html = str(sanitize_html(prepared_content))

        new_task = Tasks(
            course_id=lesson.exam_course_id,
            task_number=task_number,
            content_html=content_html,
            answer=answer or None,
            starter_code=starter_code or None,
            created_by_id=current_user.id,
            bank_origin='manual',
            is_active=True,
            max_score=1 if binding_option else None,
        )
        if binding_option:
            new_task.bank_category = 'synthetic_adaptive_draft'
            new_task.source_key = (
                f"boostudy.synthetic.adaptive-v1/{binding_option['course_id']}/"
                f"{binding_option['lesson_id']}/pending"
            )
            new_task.answer_spec = {'type': 'short_answer', 'grading_mode': 'auto'}
        db.session.add(new_task)
        db.session.flush()
        if binding_option:
            from app.ai_lab.platform_homework import _task_fingerprint
            new_task.source_key = f"boostudy.synthetic.adaptive-v1/{binding_option['course_id']}/{binding_option['lesson_id']}/{new_task.task_id}"
            new_task.answer_spec = {
                'type': 'short_answer',
                'grading_mode': 'auto',
                'synthetic_course_skill_binding': {
                    'contract': 'boostudy.synthetic-course-skill.v1',
                    'status': 'draft',
                    'course_id': binding_option['course_id'],
                    'course_version': binding_option['course_version'],
                    'lesson_id': binding_option['lesson_id'],
                    'skill_id': binding_option['skill_id'],
                    'topic_code': binding_option['topic_code'],
                    'criterion_id': binding_option['criterion_id'],
                    'pedagogical_status': 'synthetic_draft_not_expert_approved',
                    'task_fingerprint': _task_fingerprint(new_task),
                },
            }
        task_id = new_task.task_id

    # Привязываем к уроку как классную работу
    existing = LessonTask.query.filter_by(
        lesson_id=lesson.lesson_id,
        task_id=task_id,
        assignment_type=assignment_type
    ).first()

    if not existing:
        lt = LessonTask(
            lesson_id=lesson.lesson_id,
            task_id=task_id,
            assignment_type=assignment_type,
            is_visible_to_student=False,
            is_answer_visible_to_student=False,
            status='pending'
        )
        db.session.add(lt)
        db.session.commit()
    else:
        lt = existing

    # Оповещаем комнату через сокеты
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    task_payload = _lesson_room_task_payload(lt)
    if manual_title:
        task_payload['title'] = manual_title
    emit_lesson_tasks_updated(lesson.lesson_id, assignment_type, task_payload)

    return jsonify({
        'success': True,
        'task': task_payload,
        'assignment_type': assignment_type,
        'course_binding_status': 'synthetic_draft' if binding_option else 'unlinked',
    })


@lessons_bp.route('/lesson/<int:lesson_id>/task/<int:lesson_task_id>/visibility', methods=['POST'])
@login_required
def lesson_room_task_visibility(lesson_id: int, lesson_task_id: int):
    """Показывает или скрывает конкретное задание для ученика в комнате."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Управлять показом может только преподаватель'}), 403

    lesson_task = LessonTask.query.filter_by(
        lesson_id=lesson_id,
        lesson_task_id=lesson_task_id,
        assignment_type='classwork',
    ).first_or_404()
    payload = request.get_json(silent=True) or {}
    if 'visible' not in payload:
        return jsonify({'success': False, 'error': 'Не указано состояние показа'}), 400

    lesson_task.is_visible_to_student = bool(payload.get('visible'))
    from app.task_bank.exposure import TaskExposureConflict
    try:
        db.session.commit()
    except TaskExposureConflict as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': str(exc)}), 409
    task_payload = _lesson_room_task_payload(lesson_task)
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, 'classwork', task_payload)
    return jsonify({'success': True, 'task': task_payload})


@lessons_bp.route('/lesson/<int:lesson_id>/classwork/submission-settings', methods=['POST'])
@login_required
def lesson_classwork_submission_settings(lesson_id: int):
    """Включает или выключает сдачу классной работы в комнате урока."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Настраивать сдачу может только преподаватель'}), 403

    payload = request.get_json(silent=True) or {}
    enabled = payload.get('enabled')
    if not isinstance(enabled, bool):
        return jsonify({'success': False, 'error': 'Параметр enabled должен быть логическим значением'}), 400

    lesson.allow_task_submit_classwork = enabled
    db.session.commit()

    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    for lesson_task in get_sorted_assignments(lesson, 'classwork'):
        emit_lesson_tasks_updated(lesson_id, 'classwork', _lesson_room_task_payload(lesson_task))

    return jsonify({
        'success': True,
        'enabled': enabled,
        'max_attempts': _get_lesson_attempts_default(lesson, 'classwork'),
    })


@lessons_bp.route('/lesson/<int:lesson_id>/task/<int:lesson_task_id>/answer-visibility', methods=['POST'])
@login_required
def lesson_room_task_answer_visibility(lesson_id: int, lesson_task_id: int):
    """Раскрывает или скрывает эталонный ответ конкретного задания ученику."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Управлять ответом может только преподаватель'}), 403

    lesson_task = LessonTask.query.filter_by(
        lesson_id=lesson_id,
        lesson_task_id=lesson_task_id,
        assignment_type='classwork',
    ).first_or_404()
    payload = request.get_json(silent=True) or {}
    if 'visible' not in payload:
        return jsonify({'success': False, 'error': 'Не указано состояние показа ответа'}), 400

    lesson_task.is_answer_visible_to_student = bool(payload.get('visible'))
    db.session.commit()
    task_payload = _lesson_room_task_payload(lesson_task)
    from app.lessons.lesson_socket import emit_lesson_tasks_updated
    emit_lesson_tasks_updated(lesson_id, 'classwork', task_payload)
    return jsonify({'success': True, 'task': task_payload})


@lessons_bp.route('/lesson/<int:lesson_id>/content/save', methods=['POST'])
@login_required
def lesson_content_save(lesson_id):
    """Сохранение контента урока (теории)"""
    if current_user.is_student() or current_user.is_parent():
         return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    
    lesson = Lesson.query.get_or_404(lesson_id)
    data = request.get_json()
    if data and 'content' in data:
        lesson.content = data['content']
        db.session.commit()
        return jsonify({'success': True})
    return jsonify({'success': False, 'error': 'No content provided'}), 400


@lessons_bp.route('/lesson/<int:lesson_id>/content-blocks/save', methods=['POST'])
@login_required
def lesson_content_blocks_save(lesson_id):
    """Сохранение контента урока (конструктор блоков)."""
    if current_user.is_student() or current_user.is_parent():
         return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

    lesson = Lesson.query.get_or_404(lesson_id)
    data = request.get_json(silent=True) or {}
    blocks = data.get('blocks', None)
    if not isinstance(blocks, list):
        return jsonify({'success': False, 'error': 'blocks must be a list'}), 400

    cleaned = []
    for b in blocks:
        if not isinstance(b, dict):
            continue
        t = (b.get('type') or '').strip().lower()
        if t not in {'paragraph', 'callout', 'image', 'divider'}:
            continue
        item = {'type': t}
        if t == 'paragraph':
            item['text'] = (b.get('text') or '').strip()
        elif t == 'callout':
            item['title'] = (b.get('title') or '').strip()
            item['text'] = (b.get('text') or '').strip()
            item['tone'] = (b.get('tone') or 'info').strip().lower()
            if item['tone'] not in {'info', 'success', 'warning', 'danger'}:
                item['tone'] = 'info'
        elif t == 'image':
            item['url'] = (b.get('url') or '').strip()
            item['caption'] = (b.get('caption') or '').strip()
        elif t == 'divider':
            item['style'] = (b.get('style') or 'line').strip().lower()
            if item['style'] not in {'line', 'space'}:
                item['style'] = 'line'
        cleaned.append(item)

    lesson.content_blocks = cleaned
    flag_modified(lesson, "content_blocks")
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.error(f"Failed to save content blocks: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Ошибка сохранения'}), 500
    return jsonify({'success': True, 'count': len(cleaned)})

@lessons_bp.route('/lesson/<int:lesson_id>/student-notes/save', methods=['POST'])
@login_required
def lesson_student_notes_save(lesson_id):
    """Reject unversioned legacy writes that could overwrite current lesson notes."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    return jsonify({'success': False, 'error': 'Откройте комнату урока заново: старая вкладка не умеет безопасно сохранять заметки.'}), 409

@lessons_bp.route('/lesson/<int:lesson_id>/upload', methods=['POST'])
@login_required
def lesson_upload_material(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
         return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    if 'file' not in request.files:
        return jsonify({'success': False, 'error': 'No file part'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'success': False, 'error': 'No selected file'}), 400
        
    if file:
        upload_folder = _lesson_material_root(lesson_id)
        try:
            filename, file_path, _size = save_uploaded_file(
                file=file,
                base_folder=upload_folder,
                allowed_exts={'pdf', 'png', 'jpg', 'jpeg', 'webp', 'doc', 'docx', 'ppt', 'pptx', 'xlsx', 'xls', 'txt'},
                max_bytes=20 * 1024 * 1024,
            )
        except Exception as e:
            return jsonify({'success': False, 'error': f'Не удалось загрузить файл: {e}'}), 400
        
        materials = lesson.materials or []
        if isinstance(materials, str):
            try:
                materials = json.loads(materials)
            except:
                materials = []
        
        stored_name = os.path.basename(file_path)
        new_material = {
            'name': filename,
            'url': url_for('uploads.lesson_file', lesson_id=lesson_id, stored_name=stored_name),
            'type': filename.split('.')[-1].lower() if '.' in filename else 'file',
            'size': int(_size),
            'uploaded_at': moscow_now().isoformat(),
            'uploaded_by': current_user.username or 'Преподаватель',
            'storage_path': os.path.join('lessons', str(lesson_id), stored_name),
        }
        materials.append(new_material)
        lesson.materials = materials 
        
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(lesson, "materials")
        try:
            from app.telegram.sessions import ecosystem_enabled
            if ecosystem_enabled() and lesson.student and lesson.student.user_id:
                from app.notifications.service import notify_student_and_parents
                from app.telegram import deep_links
                notify_student_and_parents(
                    lesson.student, kind='lesson_material_added', title='Новые материалы урока',
                    link_url=deep_links.schedule(), meta={'lesson_id': lesson.lesson_id,
                        'material_id': stored_name, 'actor_user_id': current_user.id, 'source': 'web'},
                )
            db.session.commit()
        except Exception:
            db.session.rollback()
            try:
                os.unlink(file_path)
            except OSError:
                logger.warning('Could not remove uncommitted lesson material for lesson %s', lesson_id)
            logger.exception('Could not save lesson material for lesson %s', lesson_id)
            return jsonify({'success': False, 'error': 'Ошибка сохранения материала'}), 500
        from app.lessons.lesson_socket import emit_lesson_material_added
        emit_lesson_material_added(lesson.lesson_id, new_material)
        return jsonify({'success': True, 'material': new_material})
        
    return jsonify({'success': False, 'error': 'Unknown error'}), 500

@lessons_bp.route('/lesson/<int:lesson_id>/material/delete', methods=['POST'])
@login_required
def lesson_delete_material(lesson_id):
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
         return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    data = request.get_json()
    url_to_delete = data.get('url')
    
    if not url_to_delete:
        return jsonify({'success': False, 'error': 'No URL provided'}), 400
        
    materials = lesson.materials or []
    if isinstance(materials, str):
            try:
                materials = json.loads(materials)
            except:
                materials = []
                
    material_to_delete = next(
        (material for material in materials if material.get('url') == url_to_delete),
        None,
    )
    new_materials = [material for material in materials if material.get('url') != url_to_delete]
    
    if len(new_materials) != len(materials):
        lesson.materials = new_materials
        from sqlalchemy.orm.attributes import flag_modified
        flag_modified(lesson, "materials")
        db.session.commit()
        
        try:
             # New Room V3 records store the generated filename explicitly.
             # Fall back to the URL only for materials created before that contract.
             storage_path = str((material_to_delete or {}).get('storage_path') or '')
             filename = os.path.basename(storage_path) or (url_to_delete.split('?')[0] or '').split('/')[-1]
             safe_filename = secure_filename(filename)
             if not safe_filename:
                 raise ValueError('Некорректный путь материала')

             file_path = os.path.join(_lesson_material_root(lesson_id), safe_filename)
             if not os.path.exists(file_path):
                 file_path = os.path.join(
                     current_app.root_path,
                     'static',
                     'uploads',
                     'lessons',
                     str(lesson_id),
                     safe_filename,
                 )
             if os.path.exists(file_path):
                 os.remove(file_path)
        except Exception as e:
            logger.warning(f"Failed to delete file {url_to_delete}: {e}")

        return jsonify({'success': True})
    
    return jsonify({'success': False, 'error': 'Material not found'}), 404



@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/legacy-info', methods=['GET'])
@login_required
def lesson_whiteboard_info(lesson_id):
    """Получить информацию о доске урока."""
    try:
        lesson = Lesson.query.get_or_404(lesson_id)
        
        try:
            whiteboard = lesson.whiteboard
        except Exception as e:
            logger.warning(f"Whiteboard relationship error, trying to create table: {e}")
            try:
                from sqlalchemy import inspect
                inspector = inspect(db.engine)
                table_names = inspector.get_table_names()
                if 'LessonWhiteboards' not in table_names and 'lessonwhiteboards' not in table_names:
                    LessonWhiteboard.__table__.create(db.engine)
                    logger.info("LessonWhiteboards table created on-demand")
            except Exception as create_err:
                logger.warning(f"Could not create LessonWhiteboards table: {create_err}")
            
            return jsonify({
                'success': True,
                'exists': False,
                'whiteboard': None,
                'note': 'Whiteboard feature initializing'
            })
        
        if not whiteboard:
            return jsonify({
                'success': True,
                'exists': False,
                'whiteboard': None
            })
        
        return jsonify({
            'success': True,
            'exists': True,
            'whiteboard': {
                'id': whiteboard.id,
                'miro_board_id': whiteboard.miro_board_id,
                'miro_board_url': whiteboard.miro_board_url,
                'miro_view_link': whiteboard.miro_view_link,
                'board_name': whiteboard.board_name,
                'is_active': whiteboard.is_active,
                'allow_student_edit': whiteboard.allow_student_edit,
                'created_at': whiteboard.created_at.isoformat() if whiteboard.created_at else None
            }
        })
    except Exception as e:
        logger.error(f"Error in lesson_whiteboard_info: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/create', methods=['POST'])
@login_required
def lesson_whiteboard_create(lesson_id):
    """Создать новую доску Miro для урока."""
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Только преподаватель может создать доску'}), 403
    
    lesson = Lesson.query.get_or_404(lesson_id)
    
    if lesson.whiteboard:
        return jsonify({
            'success': False, 
            'error': 'Доска уже существует',
            'whiteboard': {
                'miro_board_id': lesson.whiteboard.miro_board_id,
                'miro_board_url': lesson.whiteboard.miro_board_url
            }
        }), 400
    
    from datetime import datetime, timedelta
    miro_token = MiroUserToken.query.filter_by(user_id=current_user.id).first()
    if not miro_token or not miro_token.access_token:
        auth_url = url_for('miro_oauth_authorize', lesson_id=lesson_id, _external=True)
        return jsonify({
            'success': False,
            'error': 'Сначала подключите Miro. Нажмите «Подключить Miro» на этой странице.',
            'auth_required': True,
            'auth_url': auth_url
        }), 400
    now = datetime.utcnow()
    if miro_token.expires_at is not None and miro_token.expires_at <= (now - timedelta(seconds=60)):
        return jsonify({
            'success': False,
            'error': 'Сессия Miro истекла. Подключите Miro заново.',
            'auth_required': True,
            'auth_url': url_for('miro_oauth_authorize', lesson_id=lesson_id, _external=True)
        }), 400
    
    try:
        from app.lessons.miro_service import get_miro_service, MiroAPIError
        
        miro = get_miro_service(access_token=miro_token.access_token)
        
        student = lesson.student
        board_name = f"Урок: {lesson.topic or 'Без темы'}"
        if student:
            board_name = f"{student.name} - {board_name}"
        
        board_data = miro.create_board(
            name=board_name,
            description=f"Интерактивная доска для урока #{lesson_id}"
        )
        
        whiteboard = LessonWhiteboard(
            lesson_id=lesson_id,
            miro_board_id=board_data.get('id'),
            miro_board_url=board_data.get('viewLink'),
            miro_view_link=board_data.get('viewLink'),
            board_name=board_name,
            is_active=True,
            allow_student_edit=True
        )
        
        db.session.add(whiteboard)
        db.session.commit()
        
        audit_logger.log(
            action='whiteboard_created',
            entity='Lesson',
            entity_id=lesson_id,
            status='success',
            metadata={'miro_board_id': whiteboard.miro_board_id}
        )
        
        return jsonify({
            'success': True,
            'whiteboard': {
                'id': whiteboard.id,
                'miro_board_id': whiteboard.miro_board_id,
                'miro_board_url': whiteboard.miro_board_url,
                'miro_view_link': whiteboard.miro_view_link,
                'board_name': whiteboard.board_name,
                'embed_url': f"https://miro.com/app/live-embed/{whiteboard.miro_board_id}/?moveToViewport=-1000,-1000,2000,2000&embedAutoplay=false"
            }
        })
        
    except MiroAPIError as e:
        logger.error(f"Miro API error creating board: {e}")
        return jsonify({'success': False, 'error': f'Ошибка Miro API: {e.message}'}), 500
    except Exception as e:
        logger.error(f"Error creating whiteboard: {e}")
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/settings', methods=['POST'])
@login_required
def lesson_whiteboard_settings(lesson_id):
    """Обновить настройки доски."""
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    
    lesson = Lesson.query.get_or_404(lesson_id)
    
    
    whiteboard = lesson.whiteboard
    if not whiteboard:
        return jsonify({'success': False, 'error': 'Доска не найдена'}), 404
    
    data = request.get_json() or {}
    
    if 'is_active' in data:
        whiteboard.is_active = bool(data['is_active'])
    
    if 'allow_student_edit' in data:
        whiteboard.allow_student_edit = bool(data['allow_student_edit'])
    
    db.session.commit()
    
    return jsonify({
        'success': True,
        'whiteboard': {
            'is_active': whiteboard.is_active,
            'allow_student_edit': whiteboard.allow_student_edit
        }
    })


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/delete', methods=['POST'])
@login_required
def lesson_whiteboard_delete(lesson_id):
    """Удалить доску (отвязать от урока, доска в Miro остаётся)."""
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    
    lesson = Lesson.query.get_or_404(lesson_id)
    
    
    whiteboard = lesson.whiteboard
    if not whiteboard:
        return jsonify({'success': False, 'error': 'Доска не найдена'}), 404
    
    miro_board_id = whiteboard.miro_board_id
    
    db.session.delete(whiteboard)
    db.session.commit()
    
    audit_logger.log(
        action='whiteboard_deleted',
        entity='Lesson',
        entity_id=lesson_id,
        status='success',
        metadata={'miro_board_id': miro_board_id}
    )
    
    return jsonify({'success': True})


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/invite', methods=['POST'])
@login_required
def lesson_whiteboard_invite(lesson_id):
    """Пригласить ученика на доску (identifier для Miro)."""
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    
    lesson = Lesson.query.get_or_404(lesson_id)
    
    
    whiteboard = lesson.whiteboard
    if not whiteboard:
        return jsonify({'success': False, 'error': 'Доска не найдена'}), 404
    
    data = request.get_json() or {}
    email = data.get('email') or data.get('identifier')
    if not email and lesson.student and getattr(lesson.student, 'user', None) and lesson.student.user:
        email = (lesson.student.user.username or '') + '@platform'
    if not email:
        return jsonify({'success': False, 'error': 'Укажите идентификатор для приглашения (identifier)'}), 400

    from datetime import datetime, timedelta
    miro_token = MiroUserToken.query.filter_by(user_id=current_user.id).first()
    if not miro_token or not miro_token.access_token:
        return jsonify({
            'success': False,
            'error': 'Сначала подключите Miro по кнопке «Подключить Miro».',
            'auth_required': True,
            'auth_url': url_for('miro_oauth_authorize', lesson_id=lesson_id, _external=True)
        }), 400
    now = datetime.utcnow()
    if miro_token.expires_at is not None and miro_token.expires_at <= (now - timedelta(seconds=60)):
        return jsonify({
            'success': False,
            'error': 'Сессия Miro истекла. Подключите Miro заново.',
            'auth_required': True,
            'auth_url': url_for('miro_oauth_authorize', lesson_id=lesson_id, _external=True)
        }), 400
    
    try:
        from app.lessons.miro_service import get_miro_service, MiroAPIError
        
        miro = get_miro_service(access_token=miro_token.access_token)
        
        role = "editor" if whiteboard.allow_student_edit else "viewer"
        
        result = miro.share_board(
            board_id=whiteboard.miro_board_id,
            email=email,
            role=role,
            message=f"Приглашение на интерактивную доску урока: {lesson.topic or 'Урок'}"
        )
        
        return jsonify({
            'success': True,
            'message': f'Приглашение отправлено',
            'role': role
        })
        
    except MiroAPIError as e:
        logger.error(f"Miro API error inviting user: {e}")
        return jsonify({'success': False, 'error': f'Ошибка Miro API: {e.message}'}), 500
    except Exception as e:
        logger.error(f"Error inviting to whiteboard: {e}")
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/embed-url', methods=['GET'])
@login_required
def lesson_whiteboard_embed_url(lesson_id):
    """Получить URL для встраивания доски."""
    lesson = Lesson.query.get_or_404(lesson_id)
    
    
    whiteboard = lesson.whiteboard
    if not whiteboard:
        return jsonify({'success': False, 'error': 'Доска не найдена'}), 404
    
    is_teacher = not (current_user.is_student() or current_user.is_parent())
    is_active = whiteboard.is_active
    can_edit = whiteboard.allow_student_edit or is_teacher
    
    board_id = whiteboard.miro_board_id
    
    if is_teacher or (is_active and can_edit):
        embed_url = f"https://miro.com/app/live-embed/{board_id}/?moveToViewport=-1000,-1000,2000,2000&embedAutoplay=false"
        mode = "edit"
    else:
        embed_url = f"https://miro.com/app/live-embed/{board_id}/?moveToViewport=-1000,-1000,2000,2000&embedAutoplay=false"
        mode = "view"
    
    miro_authorized = False
    try:
        from app.models import MiroUserToken
        from datetime import datetime
        miro_token = MiroUserToken.query.filter_by(user_id=current_user.id).first()
        if miro_token and miro_token.access_token:
            if miro_token.expires_at is None or miro_token.expires_at > datetime.utcnow():
                miro_authorized = True
    except Exception as e:
        logger.warning(f"Could not check Miro auth status: {e}")
    
    return jsonify({
        'success': True,
        'embed_url': embed_url,
        'board_url': whiteboard.miro_board_url or f"https://miro.com/app/board/{board_id}/",
        'mode': mode,
        'is_active': is_active,
        'can_edit': can_edit,
        'miro_authorized': miro_authorized
    })


@lessons_bp.route('/lesson/<int:lesson_id>/whiteboard/miro-auth-status', methods=['GET'])
@login_required
def lesson_whiteboard_miro_auth_status(lesson_id):
    """Проверить статус Miro авторизации пользователя."""
    try:
        from app.models import MiroUserToken
        from datetime import datetime
        
        miro_token = MiroUserToken.query.filter_by(user_id=current_user.id).first()
        
        if not miro_token or not miro_token.access_token:
            return jsonify({
                'success': True,
                'authorized': False,
                'auth_url': url_for('miro_oauth_authorize', lesson_id=lesson_id, _external=True)
            })
        
        if miro_token.expires_at and miro_token.expires_at <= datetime.utcnow():
            return jsonify({
                'success': True,
                'authorized': False,
                'expired': True,
                'auth_url': url_for('miro_oauth_authorize', lesson_id=lesson_id, _external=True)
            })
        
        return jsonify({
            'success': True,
            'authorized': True,
            'miro_user_id': miro_token.miro_user_id
        })
        
    except Exception as e:
        logger.error(f"Error checking Miro auth status: {e}")
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500



@lessons_bp.route('/lesson/<int:lesson_id>/videocall/room', methods=['POST'])
@login_required
def lesson_videocall_create_room(lesson_id):
    """Legacy redirect for videocall POST to V2 Studio Daily join."""
    return redirect(url_for('lessons.lesson_studio_daily_join', lesson_id=lesson_id), code=307)


@lessons_bp.route('/lesson/<int:lesson_id>/videocall/room', methods=['GET'])
@login_required
def lesson_videocall_get_room(lesson_id):
    """Legacy redirect for videocall GET to V2 Studio room."""
    return redirect(url_for('lessons.lesson_interactive_room', lesson_id=lesson_id), code=302)

def _lesson_jitsi_room_name(lesson_id: int) -> str:
    import hashlib
    from flask import current_app
    secret = current_app.config.get('SECRET_KEY', 'boostudy-lesson-secret')
    h = hashlib.sha256(f"lesson-{lesson_id}-{secret}".encode('utf-8')).hexdigest()[:10]
    return f"boostudy-lesson-{lesson_id}-{h}"


@lessons_bp.route('/lesson/<int:lesson_id>/studio/video/join', methods=['POST'])
@login_required
def lesson_studio_video_join(lesson_id: int):
    return lesson_studio_daily_join(lesson_id)


@lessons_bp.route('/lesson/<int:lesson_id>/studio/daily/join', methods=['POST'])
@login_required
def lesson_studio_daily_join(lesson_id: int):
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    
    is_teacher = _lesson_studio_is_teacher()
    user_name = getattr(current_user, 'display_name', None) or current_user.username
    room_name = f"lesson-{lesson_id}"
    jitsi_room = _lesson_jitsi_room_name(lesson_id)
    
    state = _lesson_studio_state(lesson)
    req_data = request.get_json(silent=True) or {}
    requested_provider = req_data.get('provider') or state.get('video_provider') or 'daily'
    backup_url = state.get('backup_call_url') or ''

    if requested_provider == 'jitsi':
        return jsonify({
            'success': True,
            'provider': 'jitsi',
            'room_name': jitsi_room,
            'jitsi_room': jitsi_room,
            'jitsi_domain': 'meet.jit.si',
            'user_name': user_name,
            'backup_call_url': backup_url,
        })

    try:
        room_url = DailyService.get_or_create_room(room_name)
        token = DailyService.create_meeting_token(room_name, user_name, is_teacher, str(current_user.id))
        return jsonify({
            'success': True,
            'provider': 'daily',
            'room_url': room_url,
            'token': token,
            'jitsi_room': jitsi_room,
            'jitsi_domain': 'meet.jit.si',
            'user_name': user_name,
            'backup_call_url': backup_url,
        })
    except ValueError as e:
        logger.warning(f"Daily.co configuration error for lesson {lesson_id}: {e}")
        return jsonify({
            'success': False,
            'error': 'Видеосервер не настроен или недоступен',
            'jitsi_room': jitsi_room,
            'jitsi_domain': 'meet.jit.si',
            'user_name': user_name,
            'backup_call_url': backup_url,
        }), 503
    except Exception as e:
        logger.error(f"Daily.co integration error for lesson {lesson_id}: {e}")
        return jsonify({
            'success': False,
            'error': 'Не удалось подключиться к видеосерверу',
            'jitsi_room': jitsi_room,
            'jitsi_domain': 'meet.jit.si',
            'user_name': user_name,
            'backup_call_url': backup_url,
        }), 500


@lessons_bp.route('/lesson/<int:lesson_id>/livekit/token', methods=['POST'])
@login_required
def lesson_livekit_token(lesson_id: int):
    """
    Generate a secure LiveKit JWT access token for the authenticated user
    to join the lesson's native video room.
    """
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)

    if not LiveKitService.is_enabled_for_user(current_user, lesson):
        return jsonify({
            'success': False,
            'error': 'LiveKit видеосвязь недоступна (пилотный режим)'
        }), 403

    is_teacher = _lesson_studio_is_teacher()
    user_name = getattr(current_user, 'display_name', None) or current_user.username
    user_id = str(current_user.id)
    identity = f"user-{user_id}"
    room_name = f"lesson-{lesson_id}"

    state = _lesson_studio_state(lesson)
    backup_url = state.get('backup_call_url') or ''

    metadata = {
        'user_id': user_id,
        'user_name': user_name,
        'is_teacher': is_teacher,
        'avatar_url': getattr(current_user, 'avatar_url', None) or ''
    }

    try:
        token = LiveKitService.create_token(
            room_name=room_name,
            identity=identity,
            name=user_name,
            is_teacher=is_teacher,
            metadata=metadata
        )
        return jsonify({
            'success': True,
            'token': token,
            'url': LiveKitService.get_url(request.host),
            'room_name': room_name,
            'identity': identity,
            'user_name': user_name,
            'is_teacher': is_teacher,
            'backup_call_url': backup_url,
        })
    except Exception as e:
        logger.error("Failed to generate LiveKit token for lesson %s: %s", lesson_id, e)
        return jsonify({
            'success': False,
            'error': f'Ошибка генерации токена видеосвязи: {str(e)}',
            'backup_call_url': backup_url
        }), 500


@lessons_bp.route('/lesson/<int:lesson_id>/livekit/admin/mute', methods=['POST'])
@login_required
def lesson_livekit_admin_mute(lesson_id: int):
    """Teacher-only: remotely mute a participant's audio or video track."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)

    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    data = request.get_json(silent=True) or {}
    identity = data.get('identity')
    track_sid = data.get('track_sid')
    muted = bool(data.get('muted', True))

    if not identity or not track_sid:
        return jsonify({'success': False, 'error': 'Не указан identity или track_sid'}), 400

    room_name = f"lesson-{lesson_id}"
    ok, msg = LiveKitService.admin_mute_participant(room_name, identity, track_sid, muted)
    return jsonify({'success': ok, 'message': msg}), (200 if ok else 502)


@lessons_bp.route('/lesson/<int:lesson_id>/livekit/admin/remove', methods=['POST'])
@login_required
def lesson_livekit_admin_remove(lesson_id: int):
    """Teacher-only: kick/remove participant from video room."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)

    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    data = request.get_json(silent=True) or {}
    identity = data.get('identity')
    if not identity:
        return jsonify({'success': False, 'error': 'Не указан identity'}), 400

    room_name = f"lesson-{lesson_id}"
    ok, msg = LiveKitService.admin_remove_participant(room_name, identity)
    return jsonify({'success': ok, 'message': msg}), (200 if ok else 502)


@lessons_bp.route('/lesson/<int:lesson_id>/livekit/admin/end', methods=['POST'])
@login_required
def lesson_livekit_admin_end(lesson_id: int):
    """Teacher-only: end video call room for everyone."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)

    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Недостаточно прав'}), 403

    room_name = f"lesson-{lesson_id}"
    ok, msg = LiveKitService.admin_delete_room(room_name)
    return jsonify({'success': ok, 'message': msg}), (200 if ok else 502)


@lessons_bp.route('/lesson/<int:lesson_id>/tasks/insert', methods=['POST'])
@login_required
def lesson_room_insert_tasks(lesson_id: int):
    """
    Интеграционная вставка заданий в урок (из банка заданий или домашней работы).
    Создает изолированную рабочую копию LessonTask с сохранением provenance метаданных,
    не перезаписывая оригинальную работу/ответ ученика в Homework.
    """
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Только преподаватель может добавлять задания в урок'}), 403

    payload = request.get_json(silent=True) or {}
    source_assignment_id = payload.get('source_assignment_id')
    source_submission_id = payload.get('source_submission_id')
    source_assignment_task_id = payload.get('source_assignment_task_id') or payload.get('assignment_task_id')
    source_task_id = payload.get('source_task_id') or payload.get('task_id')
    task_ids = payload.get('task_ids') or []
    if source_task_id and source_task_id not in task_ids:
        task_ids.append(source_task_id)

    assignment_type = str(payload.get('assignment_type') or 'classwork').strip().lower()
    if assignment_type not in {'classwork', 'homework'}:
        assignment_type = 'classwork'

    if source_assignment_task_id and not task_ids:
        at = AssignmentTask.query.get(source_assignment_task_id)
        if at and at.task_id:
            task_ids.append(at.task_id)

    if not task_ids:
        return jsonify({'success': False, 'error': 'Не указаны задания для добавления'}), 400

    from core.db_models import utc_now
    from app.task_workspace.service import (
        resolve_workspace_context,
        load_workspace_multi_file_state,
        save_workspace_code,
    )
    from app.lessons.lesson_socket import emit_lesson_tasks_updated

    inserted_tasks = []
    lesson_summaries = dict(lesson.review_summaries or {})
    provenance_map = dict(lesson_summaries.get('task_provenance') or {})

    for tid in task_ids:
        task = Tasks.query.get(tid)
        if not task:
            continue

        source_answer = None
        source_sub = None
        if source_submission_id:
            source_sub = Submission.query.get(source_submission_id)
            if source_sub:
                if source_assignment_task_id:
                    source_answer = Answer.query.filter_by(
                        submission_id=source_sub.submission_id,
                        assignment_task_id=source_assignment_task_id
                    ).first()
                else:
                    at_match = AssignmentTask.query.filter_by(
                        assignment_id=source_sub.assignment_id,
                        task_id=tid
                    ).first()
                    if at_match:
                        source_answer = Answer.query.filter_by(
                            submission_id=source_sub.submission_id,
                            assignment_task_id=at_match.assignment_task_id
                        ).first()

        lt = LessonTask(
            lesson_id=lesson.lesson_id,
            task_id=tid,
            assignment_type=assignment_type,
            is_error_review=True,
            is_visible_to_student=True,
            is_answer_visible_to_student=False,
            status='pending',
            student_submission=(source_answer.student_code if source_answer and source_answer.student_code else (task.starter_code or '')),
            student_answer=(source_answer.value if source_answer and source_answer.value else ''),
            submission_correct=None,
        )
        db.session.add(lt)
        db.session.flush()

        prov_info = {
            'origin': 'assignment_submission' if source_sub else 'task_bank',
            'source_assignment_id': source_assignment_id or (source_sub.assignment_id if source_sub else None),
            'source_submission_id': source_submission_id,
            'source_task_id': tid,
            'source_assignment_task_id': (source_answer.assignment_task_id if source_answer else source_assignment_task_id),
            'inserted_by': current_user.id,
            'inserted_at': utc_now().isoformat(),
        }
        provenance_map[str(lt.lesson_task_id)] = prov_info

        if source_sub and source_answer:
            try:
                source_ctx = resolve_workspace_context(
                    context_type='submission_task',
                    context_id=source_sub.submission_id,
                    assignment_task_id=source_answer.assignment_task_id,
                    user=current_user,
                )
                mf_state = load_workspace_multi_file_state(source_ctx)
                if mf_state and mf_state.get('files'):
                    lesson_task_ctx = resolve_workspace_context(
                        context_type='lesson_task',
                        context_id=lesson.lesson_id,
                        lesson_task_id=lt.lesson_task_id,
                        user=current_user,
                    )
                    save_workspace_code(
                        lesson_task_ctx,
                        code=lt.student_submission or '',
                        answer=lt.student_answer or '',
                        files=mf_state.get('files'),
                        open_tabs=mf_state.get('open_tabs'),
                        active_file=mf_state.get('active_file'),
                    )
            except Exception as e:
                logger.warning(f"Could not copy VirtualFS state for inserted task {lt.lesson_task_id}: {e}")

        payload_item = _lesson_room_task_payload(lt)
        inserted_tasks.append(payload_item)
        emit_lesson_tasks_updated(lesson.lesson_id, assignment_type, payload_item)

    lesson_summaries['task_provenance'] = provenance_map
    lesson.review_summaries = lesson_summaries
    flag_modified(lesson, 'review_summaries')
    db.session.commit()

    return jsonify({
        'success': True,
        'tasks': inserted_tasks,
        'count': len(inserted_tasks),
    })


@lessons_bp.route('/lesson/<int:lesson_id>/kick', methods=['POST'])
@login_required
def lesson_room_kick(lesson_id: int):
    """Исключить участника из урока и заблокировать до явного разблокирования."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Только преподаватель может исключать участников'}), 403

    payload = request.get_json(silent=True) or {}
    target_user_id = payload.get('user_id')
    if not target_user_id:
        return jsonify({'success': False, 'error': 'Не указан user_id'}), 400
    if int(target_user_id) == current_user.id:
        return jsonify({'success': False, 'error': 'Преподаватель не может исключить сам себя'}), 400

    from core.db_models import LessonParticipantBan, utc_now
    existing = LessonParticipantBan.query.filter_by(
        lesson_id=lesson.lesson_id,
        user_id=int(target_user_id),
        is_active=True
    ).first()
    if not existing:
        ban = LessonParticipantBan(
            lesson_id=lesson.lesson_id,
            user_id=int(target_user_id),
            banned_by_user_id=current_user.id,
            is_active=True,
            banned_at=utc_now(),
        )
        db.session.add(ban)
        db.session.commit()

    try:
        from app.runtime_state import get_redis_client
        client = get_redis_client()
        if client:
            client.sadd(f"lesson:{lesson.lesson_id}:banned_users", str(target_user_id))
    except Exception:
        pass

    try:
        from app.services.livekit_service import LiveKitService
        LiveKitService.admin_remove_participant(
            room_name=f"lesson-{lesson.lesson_id}",
            identity=f"user-{target_user_id}",
        )
    except Exception:
        pass

    try:
        from flask import current_app
        socketio = getattr(current_app, 'socketio', None)
        if socketio:
            from app.lessons.lesson_socket import _room, _connections_key, _presence_key, _lesson_presence, _prune_stale_connections
            from app.runtime_state import smembers, hdel, delete

            kick_payload = {
                "lesson_id": lesson.lesson_id,
                "user_id": int(target_user_id),
                "message": "Преподаватель ограничил доступ к уроку.",
                "redirect_url": "/schedule",
            }
            conn_sids = set(smembers(_connections_key(lesson.lesson_id, int(target_user_id))) or [])
            target_info = _lesson_presence.get(lesson.lesson_id, {}).pop(int(target_user_id), None)
            if target_info and target_info.get("sid"):
                conn_sids.add(target_info["sid"])

            for sid in conn_sids:
                try:
                    socketio.emit("lesson_kicked", kick_payload, room=sid, namespace="/lesson")
                except Exception:
                    pass

            socketio.emit("lesson_kicked", kick_payload, room=f"lesson-{lesson.lesson_id}", namespace="/lesson")
            socketio.emit("lesson_kicked", kick_payload, room=_room(lesson.lesson_id), namespace="/lesson")
            socketio.emit("lesson_kicked", kick_payload, room=f"lesson_{lesson.lesson_id}_user_{target_user_id}", namespace="/lesson")

            server = getattr(socketio, 'server', None)
            def _deferred_disconnect():
                import time
                time.sleep(0.6)
                for sid in conn_sids:
                    try:
                        if server:
                            server.disconnect(sid, namespace="/lesson")
                        else:
                            socketio.disconnect(sid=sid, namespace="/lesson")
                    except Exception:
                        pass
            import threading
            threading.Thread(target=_deferred_disconnect, daemon=True).start()

            hdel(_presence_key(lesson.lesson_id), str(target_user_id))
            delete(_connections_key(lesson.lesson_id, int(target_user_id)))
            if lesson.lesson_id in _lesson_presence:
                _lesson_presence[lesson.lesson_id].pop(int(target_user_id), None)

            from app.lessons.lesson_socket import emit_lesson_presence
            emit_lesson_presence(lesson.lesson_id)
    except Exception as ex:
        import logging
        logging.getLogger(__name__).warning("Error broadcasting lesson_kicked: %s", ex)

    return jsonify({'success': True, 'kicked_user_id': int(target_user_id)})


@lessons_bp.route('/lesson/<int:lesson_id>/unban', methods=['POST'])
@login_required
def lesson_room_unban(lesson_id: int):
    """Снять ограничение на доступ участника к уроку."""
    lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    if not _lesson_studio_is_teacher():
        return jsonify({'success': False, 'error': 'Только преподаватель может разблокировать участника'}), 403

    payload = request.get_json(silent=True) or {}
    target_user_id = payload.get('user_id')
    if not target_user_id:
        return jsonify({'success': False, 'error': 'Не указан user_id'}), 400

    from core.db_models import LessonParticipantBan, utc_now
    active_bans = LessonParticipantBan.query.filter_by(
        lesson_id=lesson.lesson_id,
        user_id=int(target_user_id),
        is_active=True
    ).all()
    for b in active_bans:
        b.is_active = False
        b.unbanned_at = utc_now()

    try:
        from app.runtime_state import get_redis_client
        client = get_redis_client()
        if client:
            client.srem(f"lesson:{lesson.lesson_id}:banned_users", str(target_user_id))
    except Exception:
        pass

    db.session.commit()

    try:
        from flask import current_app
        socketio = getattr(current_app, 'socketio', None)
        if socketio:
            from app.lessons.lesson_socket import _room, emit_lesson_presence
            socketio.emit(
                "lesson_unbanned",
                {"lesson_id": lesson.lesson_id, "user_id": int(target_user_id)},
                room=f"lesson-{lesson.lesson_id}",
                namespace="/lesson"
            )
            socketio.emit(
                "lesson_unbanned",
                {"lesson_id": lesson.lesson_id, "user_id": int(target_user_id)},
                room=_room(lesson.lesson_id),
                namespace="/lesson"
            )
            emit_lesson_presence(lesson.lesson_id)
    except Exception:
        pass

    return jsonify({'success': True, 'unbanned_user_id': int(target_user_id)})


@lessons_bp.route('/lesson/<int:lesson_id>/banned-participants', methods=['GET'])
@login_required
def lesson_banned_participants(lesson_id: int):
    """Получить список заблокированных участников урока."""
    lesson = Lesson.query.get_or_404(lesson_id)
    _lesson_studio_access(lesson)
    from app.lessons.lesson_socket import _get_banned_participants
    return jsonify({'success': True, 'banned': _get_banned_participants(lesson.lesson_id)})
