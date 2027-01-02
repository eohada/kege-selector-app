"""
Маршруты генератора заданий (универсальный — ЕГЭ / ОГЭ)
"""
import json
import logging
import os
import re
import uuid
from flask import abort, render_template, request, redirect, url_for, flash, jsonify, current_app
from flask_login import login_required, current_user
from sqlalchemy import and_, or_, func, text, delete, case
from sqlalchemy.orm import joinedload

from app.utils.jinja_filters import (
    normalize_task_attachments,
    normalize_task_content_assets,
    normalize_task_content_urls,
    normalize_task_plain_text_to_html,
    prepare_task_content_html,
)

from app.task_generator import task_generator_bp
from app.task_generator.forms import TaskSelectionForm, ResetForm, TaskSearchForm
from app.models import (
    Lesson,
    Student,
    Assignment,
    Tasks,
    LessonTask,
    StudentTaskSeen,
    UsageHistory,
    db,
    TaskTemplate,
    TemplateTask,
    TaskBookmark,
    Course,
    CourseTaskTemplate,
    TaskSolution,
    SkippedTasks,
    BlacklistTasks,
    TaskReview,
    AssignmentTask,
    TrainerSession,
    TrainerLlmLog,
    AnalyticsEvent,
    UserTaskMMR,
    task_topics,
)
from core.db_models import moscow_now
from app.auth.rbac_utils import has_permission
from core.selector_logic import (
    get_unique_tasks, record_usage, record_skipped, record_blacklist,
    reset_history, reset_skipped, reset_blacklist,
    get_accepted_tasks, get_skipped_tasks, get_next_unique_task,
    _active_seen_params,
)
from core.audit_logger import audit_logger
from app.notifications.service import enqueue_assignment_notification
from app.task_bank.answer_safety import answer_appears_in_labeled_example

logger = logging.getLogger(__name__)

base_dir = os.path.abspath(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
db_path = os.path.join(base_dir, 'data', 'keg_tasks.db')

_EXCLUDED_BANK_INGEST_STATUSES = (
    'retired_2027',
    'duplicate',
    'needs_reclass',
    'needs_reclassification',
    'demo_2027_exp',
    'demo_2027_experimental',
)


def _apply_default_bank_order(query):
    """Стабильная сортировка банка:
    1) официальные (is_official=TRUE);
    2) актуальные для практики (is_official=FALSE, без 'Устаревший'/'Старый');
    3) устаревшие прототипы (Редактор №12, старый №27 и т.п.).
    Внутри группы — приоритет проверенных источников, затем task_id ASC."""
    actual_rank = case(
        (Tasks.is_official.is_(True), 0),
        (
            or_(
                Tasks.official_note.ilike('Устаревший%'),
                Tasks.official_note.ilike('Старый%'),
            ),
            2,
        ),
        else_=1,
    )
    source_rank = case(
        (
            or_(
                Tasks.source_name.ilike('ФИПИ%'),
                Tasks.source_name.ilike('Открытый банк ФИПИ%'),
                Tasks.source_name.ilike('КЕГЭ%'),
            ),
            0,
        ),
        (
            or_(
                Tasks.source_name.ilike('BooStudy%'),
                Tasks.bank_origin == 'imported',
            ),
            1,
        ),
        (Tasks.bank_origin == 'manual', 2),
        else_=3,
    )
    return query.order_by(actual_rank.asc(), source_rank.asc(), Tasks.task_id.asc())


def _can_view_inactive_queue() -> bool:
    """Просмотр очереди неактивных задач доступен только администраторам/модераторам банка."""
    try:
        return bool(
            current_user
            and current_user.is_authenticated
            and (
                current_user.is_admin()
                or current_user.is_creator()
                or has_permission(current_user, 'task.manage')
            )
        )
    except Exception:
        return False


def _active_exposure_filter():
    """SQLAlchemy-условие активной блокировки StudentTaskSeen (согласовано с exposure.py)."""
    seen_params = _active_seen_params()
    return or_(
        StudentTaskSeen.expires_at > seen_params['seen_now'],
        and_(
            StudentTaskSeen.expires_at.is_(None),
            StudentTaskSeen.normal_use_count > 0,
            StudentTaskSeen.last_seen_at >= seen_params['legacy_seen_after'],
        ),
    )


def _resolve_synthetic_task_context(course_id: int, lesson_id: int):
    """Resolve only an explicit lesson in the verified isolated synthetic DB."""
    from app.ai_lab.database_safety import has_verified_safe_ai_lab_db
    from core.db_models import LearningTrajectory

    if not has_verified_safe_ai_lab_db():
        return None, None
    course = LearningTrajectory.query.filter_by(
        course_id=course_id,
        is_template=False,
        status='active',
    ).first()
    if not course or not course.student_id:
        return None, None
    lesson = Lesson.query.filter_by(
        lesson_id=lesson_id,
        learning_trajectory_id=course.course_id,
        student_id=course.student_id,
    ).first()
    if not lesson or str(lesson.status or '').casefold() not in {
        'planned', 'scheduled', 'in_progress', 'completed'
    }:
        return None, None
    return course, lesson


def _difficulty_label_ru(task: Tasks | None) -> str:
    if not task:
        return 'Не указана'
    if getattr(task, 'kege_tier_label_ru', None):
        return str(task.kege_tier_label_ru)
    level = getattr(task, 'difficulty_level', None)
    if level == 1:
        return 'База'
    if level == 2:
        return 'Стандарт'
    if level == 3:
        return 'Хард'
    return 'Не указана'


def _resolve_target_user_id(*, lesson_id=None, recipient_ids=None) -> int | None:
    if lesson_id:
        lesson = Lesson.query.options(db.joinedload(Lesson.student)).get(lesson_id)
        if lesson and lesson.student and lesson.student.user_id:
            return int(lesson.student.user_id)
    ids = [int(x) for x in (recipient_ids or []) if x is not None]
    if len(ids) == 1:
        student = Student.query.filter_by(student_id=ids[0]).first()
        if student and student.user_id:
            return int(student.user_id)
    return None


def _get_user_task_mmr(user_id: int | None, task_number: int | None) -> float | None:
    if not user_id or not task_number:
        return None
    row = UserTaskMMR.query.filter_by(user_id=user_id, task_type=int(task_number)).first()
    return float(row.mmr) if row and row.mmr is not None else None


def _mmr_by_task_number(user_id: int | None, task_numbers: list[int]) -> dict[int, float]:
    if not user_id or not task_numbers:
        return {}
    nums = sorted({int(n) for n in task_numbers if n is not None})
    if not nums:
        return {}
    rows = UserTaskMMR.query.filter(
        UserTaskMMR.user_id == user_id,
        UserTaskMMR.task_type.in_(nums),
    ).all()
    out: dict[int, float] = {}
    for row in rows:
        if row.task_type is not None and row.mmr is not None:
            out[int(row.task_type)] = float(row.mmr)
    return out


def _task_generator_page_url(
    *,
    lesson_id=None,
    assignment_type='homework',
    template_id=None,
    exam_course_id=None,
    recipient_ids=None,
    task_ids=None,
    bank_page=1,
    bank_per_page=25,
    bank_course_id=None,
    bank_task_number=None,
    bank_task_id=None,
    bank_only_manual=False,
    bank_origin_filter=None,
    bank_difficulty=None,
    bank_open=False,
    bank_show_inactive=False,
    return_edit=None,
):
    """Единая точка сборки URL страницы генератора (поток + банк в одном месте)."""
    kwargs = {'assignment_type': assignment_type or 'homework'}
    if lesson_id is not None:
        kwargs['lesson_id'] = lesson_id
    if template_id is not None:
        kwargs['template_id'] = template_id
    if exam_course_id is not None:
        kwargs['exam_course_id'] = exam_course_id
    if return_edit is not None:
        try:
            kwargs['return_edit'] = int(return_edit)
        except (TypeError, ValueError):
            pass
    if recipient_ids:
        kwargs['recipient_ids'] = ','.join(str(x) for x in recipient_ids)
    if task_ids:
        kwargs['task_ids'] = ','.join(str(int(x)) for x in task_ids if str(x).strip())
    kwargs['bank_page'] = max(1, int(bank_page or 1))
    if bank_per_page and int(bank_per_page) != 25:
        kwargs['bank_per_page'] = int(bank_per_page)
    if bank_course_id is not None:
        kwargs['bank_course_id'] = int(bank_course_id)
    if bank_task_number is not None:
        kwargs['bank_task_number'] = int(bank_task_number)
    if bank_task_id is not None:
        kwargs['bank_task_id'] = int(bank_task_id)
    if bank_origin_filter in ('author', 'manual', 'other'):
        kwargs['bank_origin_filter'] = bank_origin_filter
    if bank_difficulty is not None:
        kwargs['bank_difficulty'] = int(bank_difficulty)
    if bank_only_manual:
        kwargs['bank_only_manual'] = 1
    if bank_open:
        kwargs['bank_open'] = 1
        kwargs['gen_tab'] = 'bank'
    if bank_show_inactive:
        kwargs['bank_show_inactive'] = 1
    return url_for('task_generator.task_generator', **kwargs)


def _require_task_generator_access() -> None:
    """
    Генератор — инструмент управления банком заданий.
    Должен быть недоступен ученикам/родителям (и всем без права task.manage).
    """
    try:
        if current_user and current_user.is_authenticated and (
            current_user.is_admin()
            or current_user.is_creator()
            or has_permission(current_user, 'task.manage')
        ):
            return
    except Exception:
        pass
    from flask import abort
    abort(403)


def _require_manual_task_create_access() -> None:
    """Создание своей задачи доступно преподавателю, который может выдать работу."""
    try:
        if current_user and current_user.is_authenticated and (
            current_user.is_admin()
            or current_user.is_creator()
            or has_permission(current_user, 'task.manage')
            or has_permission(current_user, 'assignment.create')
        ):
            return
    except Exception:
        pass
    from flask import abort
    abort(403)


def _synthetic_adaptive_draft_author_ids() -> set[int]:
    """Expose draft tasks only to allowlisted authors in the verified AI Lab database."""
    if not current_user.is_authenticated:
        return set()
    try:
        from app.ai_lab.database_safety import has_verified_safe_ai_lab_db
        from app.ai_lab.platform_homework import _allowlisted_actor_ids, _allowlisted_task_author_ids
        from app.ai_lab.provider import is_local_ai_lab_enabled

        if (not has_verified_safe_ai_lab_db() or not is_local_ai_lab_enabled()
                or int(current_user.id) not in _allowlisted_actor_ids()):
            return set()
        return {
            int(author_id)
            for author_id in _allowlisted_task_author_ids()
            if author_id is not None
        }
    except Exception:
        current_app.logger.warning(
            'Synthetic draft task bank access disabled because safe-mode verification failed',
            exc_info=True,
        )
        return set()


@task_generator_bp.route('/sandbox/task_generator', methods=['GET', 'POST'])
@task_generator_bp.route('/sandbox/task_generator/<int:lesson_id>', methods=['GET', 'POST'])
@task_generator_bp.route('/task-generator/<int:lesson_id>', methods=['GET', 'POST'])
@task_generator_bp.route('/task-generator', methods=['GET', 'POST'])
@login_required
def task_generator(lesson_id=None):
    """Генератор заданий (ЕГЭ / ОГЭ)"""
    _require_task_generator_access()
    if request.path.startswith('/sandbox/task_generator'):
        canonical_query = request.args.to_dict(flat=True)
        if lesson_id is not None:
            canonical_query['lesson_id'] = lesson_id
        return redirect(url_for('task_generator.task_generator', **canonical_query))

    lesson = None
    student = None
    if lesson_id is None:
        lesson_id = request.args.get('lesson_id', type=int)
    
    assignment_type = request.args.get('assignment_type') or request.form.get('assignment_type') or 'homework'
    assignment_type = assignment_type if assignment_type in ['homework', 'classwork', 'exam'] else 'homework'
    assignment_id = request.args.get('assignment_id', type=int) or request.args.get('assignment', type=int)
    template_id = request.args.get('template_id', type=int)  # Получаем template_id из запроса
    return_edit = request.args.get('return_edit', type=int) or assignment_id
    seed_task_id = request.args.get('seed_task_id', type=int)
    seed_task = None
    
    if not lesson_id and assignment_type == 'classwork':
        assignment_type = 'homework'
    
    if lesson_id:
        lesson = Lesson.query.options(db.joinedload(Lesson.student)).get_or_404(lesson_id)
        student = lesson.student

    exam_course_id = request.args.get('exam_course_id', type=int) or request.form.get('exam_course_id', type=int)
    if not exam_course_id:
        default_course = Course.query.filter_by(is_active=True).first()
        exam_course_id = default_course.id if default_course else None

    selection_form = TaskSelectionForm()
    reset_form = ResetForm()
    search_form = TaskSearchForm()

    try:
        if exam_course_id:
            templates = CourseTaskTemplate.query.filter_by(course_id=exam_course_id).order_by(CourseTaskTemplate.task_number).all()
            template_numbers = {t.task_number for t in templates}
            available_types = (
                db.session.query(Tasks.task_number).distinct()
                .filter(Tasks.course_id == exam_course_id)
                .order_by(Tasks.task_number).all()
            )
            choices = [(t[0], f'Задание {t[0]}') for t in available_types]
            missing = sorted(template_numbers - {t[0] for t in available_types})
            choices += [(n, f'Задание {n} (не загружено)') for n in missing]
            choices.sort(key=lambda x: x[0])
        else:
            available_types = db.session.query(Tasks.task_number).distinct().order_by(Tasks.task_number).all()
            choices = [(t[0], f'Задание {t[0]}') for t in available_types]

        if not choices:
            flash('База данных пуста! Запустите парсер для заполнения.', 'warning')
            choices = [(i, f'Задание {i} (не загружено)') for i in range(1, 28)]

        selection_form.task_type.choices = choices
        reset_form.task_type_reset.choices = [('all', 'Всех заданий')] + choices

    except Exception as e:
        flash(f'Ошибка загрузки типов заданий: {str(e)}', 'danger')
        choices = [(i, f'Задание {i}') for i in range(1, 28)]
        selection_form.task_type.choices = choices
        reset_form.task_type_reset.choices = [('all', 'Всех заданий')] + choices

    if seed_task_id:
        try:
            seed_task = Tasks.query.filter_by(task_id=seed_task_id).first()
            if seed_task:
                selection_form.task_type.data = seed_task.task_number
        except Exception as e:
            logger.warning(f"Не удалось загрузить seed_task_id={seed_task_id}: {e}")
            seed_task = None


    if reset_form.reset_submit.data and reset_form.validate_on_submit():
        task_type_to_reset = reset_form.task_type_reset.data
        reset_type = reset_form.reset_type.data

        task_type_int = None if task_type_to_reset == 'all' else int(task_type_to_reset)

        if reset_type == 'accepted':
            reset_history(task_type=task_type_int)
            audit_logger.log(
                action='reset_history',
                entity='Task',
                entity_id=None,
                status='success',
                metadata={'task_type': task_type_int}
            )
            flash('История принятых заданий сброшена.', 'success')
        elif reset_type == 'skipped':
            reset_skipped(task_type=task_type_int)
            audit_logger.log(
                action='reset_skipped',
                entity='Task',
                entity_id=None,
                status='success',
                metadata={'task_type': task_type_int}
            )
            flash('История пропущенных заданий сброшена.', 'success')
        elif reset_type == 'blacklist':
            reset_blacklist(task_type=task_type_int)
            audit_logger.log(
                action='reset_blacklist',
                entity='Task',
                entity_id=None,
                status='success',
                metadata={'task_type': task_type_int}
            )
            flash('Черный список очищен.', 'success')
        elif reset_type == 'all':
            reset_history(task_type=task_type_int)
            reset_skipped(task_type=task_type_int)
            reset_blacklist(task_type=task_type_int)
            audit_logger.log(
                action='reset_all_history',
                entity='Task',
                entity_id=None,
                status='success',
                metadata={'task_type': task_type_int}
            )
            flash('Вся история сброшена.', 'success')

        _reset_redirect = {'assignment_type': assignment_type}
        if lesson_id:
            _reset_redirect['lesson_id'] = lesson_id
        if template_id:
            _reset_redirect['template_id'] = template_id
        if return_edit:
            _reset_redirect['return_edit'] = return_edit
        if exam_course_id:
            _reset_redirect['exam_course_id'] = exam_course_id
        return redirect(url_for('task_generator.task_generator', **_reset_redirect))
    
    if search_form.search_submit.data and search_form.validate_on_submit():
        if not lesson_id:
            try:
                lesson_id_from_form = request.form.get('lesson_id')
                lesson_id = int(lesson_id_from_form) if lesson_id_from_form not in (None, '', False) else None
            except Exception:
                lesson_id = None
        task_id_str = search_form.task_id.data.strip()
        try:
            task_id_int = int(task_id_str)
            logger.info(f"Поиск задания с ID: {task_id_str}")
            
            task = Tasks.query.filter(Tasks.site_task_id == task_id_str).first()
            found_by_site_task_id = bool(task)
            
            if not task:
                task = Tasks.query.filter_by(task_id=task_id_int).first()
            
            if task:
                added_to_lesson = False
                added_to_template = False
                added_to_history = False

                if lesson_id:
                    lesson = Lesson.query.get(lesson_id)
                    if not lesson:
                        flash('Урок не найден.', 'danger')
                        return redirect(url_for('task_generator.task_generator', assignment_type=assignment_type))

                    try:
                        added_to_lesson = _attach_task_to_lesson(task.task_id, lesson, assignment_type)
                        if template_id:
                            added_to_template = _attach_task_to_template(task.task_id, template_id)

                        if added_to_lesson and lesson.student:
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
                                task_ids=[task.task_id],
                                link_url=link_url,
                            )

                        db.session.commit()

                        if added_to_lesson:
                            from app.lessons.lesson_socket import emit_lesson_tasks_updated
                            emit_lesson_tasks_updated(lesson.lesson_id, assignment_type or 'homework')
                    except Exception as e:
                        db.session.rollback()
                        logger.error(f"Ошибка при добавлении задания по ID: {e}", exc_info=True)
                        flash('Ошибка при добавлении задания в урок.', 'danger')
                        return redirect(url_for('task_generator.task_generator', lesson_id=lesson_id, assignment_type=assignment_type))

                elif template_id:
                    try:
                        added_to_template = _attach_task_to_template(task.task_id, template_id)
                        db.session.commit()
                    except Exception as e:
                        db.session.rollback()
                        logger.error(f"Ошибка при добавлении задания в шаблон: {e}", exc_info=True)
                        flash('Ошибка при добавлении задания в шаблон.', 'danger')
                        return redirect(url_for('task_generator.task_generator', assignment_type=assignment_type, template_id=template_id))
                else:
                    try:
                        record_usage([task.task_id])
                        added_to_history = True
                    except Exception as e:
                        logger.error(f"Ошибка при добавлении задания в историю принятых: {e}", exc_info=True)
                        flash('Ошибка при сохранении задания.', 'danger')
                        return redirect(url_for('task_generator.task_generator', assignment_type=assignment_type))

                audit_logger.log(
                    action='search_and_add_task',
                    entity='Task',
                    entity_id=task.task_id,
                    status='success',
                    metadata={
                        'search_id': task_id_str,
                        'found_task_id': task.task_id,
                        'site_task_id': task.site_task_id,
                        'task_number': task.task_number,
                        'lesson_id': lesson_id,
                        'assignment_type': assignment_type,
                        'added_to_lesson': added_to_lesson,
                        'added_to_template': added_to_template,
                        'added_to_history': added_to_history,
                    }
                )
                redirect_url_params = {
                    'assignment_type': assignment_type,
                    'seed_task_id': task.task_id,
                }
                if lesson_id:
                    redirect_url_params['lesson_id'] = lesson_id
                if template_id:
                    redirect_url_params['template_id'] = template_id
                if return_edit:
                    redirect_url_params['return_edit'] = return_edit
                if exam_course_id:
                    redirect_url_params['exam_course_id'] = exam_course_id

                if lesson_id:
                    if added_to_lesson:
                        if added_to_template:
                            flash(f'Задание #{task.task_id} добавлено в урок и в шаблон. Номер задания: {task.task_number}.', 'success')
                        else:
                            flash(f'Задание #{task.task_id} добавлено в урок. Номер задания: {task.task_number}.', 'success')
                    else:
                        flash(f'Задание #{task.task_id} уже есть в уроке. Номер задания: {task.task_number}.', 'warning')
                else:
                    if added_to_template:
                        flash(f'Задание #{task.task_id} добавлено в шаблон. Номер задания: {task.task_number}.', 'success')
                    elif added_to_history:
                        flash(f'Задание #{task.task_id} добавлено в принятые. Номер задания: {task.task_number}.', 'success')
                    else:
                        flash(f'Задание #{task.task_id} добавлено в поток. Дальше можно продолжать по номеру {task.task_number}.', 'success')
                return redirect(url_for('task_generator.task_generator', **redirect_url_params))
            else:
                flash(f'Задание с ID {task_id_str} не найдено в базе данных.', 'warning')
        except ValueError:
            flash('Некорректный ID задания. Введите число (например, 23715, 3348).', 'danger')
        except Exception as e:
            logger.error(f"Ошибка при поиске задания {task_id_str}: {e}", exc_info=True)
            flash(f'Ошибка при поиске задания: {str(e)}', 'danger')
            audit_logger.log(
                action='search_and_add_task',
                entity='Task',
                entity_id=None,
                status='error',
                metadata={
                    'task_id': task_id_str,
                    'error': str(e)
                }
            )
    
    recipient_ids = []
    raw_sids = request.args.get('student_ids') or request.args.get('recipient_ids')
    if raw_sids:
        try:
            recipient_ids = [int(x.strip()) for x in str(raw_sids).split(',') if x.strip() and x.strip().isdigit()]
        except (TypeError, ValueError):
            recipient_ids = []
    current_task_ids = []
    raw_task_ids = request.args.get('task_ids')
    if raw_task_ids:
        try:
            current_task_ids = [
                int(x.strip()) for x in str(raw_task_ids).split(',')
                if x.strip() and x.strip().isdigit()
            ]
        except (TypeError, ValueError):
            current_task_ids = []
    elif assignment_id:
        try:
            from core.db_models import AssignmentTask
            ats = AssignmentTask.query.filter_by(assignment_id=assignment_id).order_by(AssignmentTask.order_index.asc()).all()
            current_task_ids = [int(at.task_id) for at in ats if at.task_id]
        except Exception as ex:
            logger.warning(f"Failed to load task_ids for assignment_id={assignment_id}: {ex}")
            current_task_ids = []
    bank_selected_task_meta = []
    if current_task_ids:
        try:
            selected_tasks = Tasks.query.filter(Tasks.task_id.in_(current_task_ids)).all()
            by_id = {int(t.task_id): t for t in selected_tasks}
            for task_id in current_task_ids:
                t = by_id.get(int(task_id))
                if not t:
                    continue
                bank_selected_task_meta.append({
                    'task_id': int(t.task_id),
                    'task_number': int(t.task_number) if t.task_number is not None else None,
                    'difficulty_level': int(t.difficulty_level) if t.difficulty_level in (1, 2, 3) else 2,
                })
        except Exception as ex:
            logger.warning(f'failed to load selected task meta: {ex}')
            bank_selected_task_meta = []
    target_user_id = _resolve_target_user_id(lesson_id=lesson_id, recipient_ids=recipient_ids)

    all_courses = Course.query.filter_by(is_active=True).order_by(Course.title).all()
    active_course = Course.query.get(exam_course_id) if exam_course_id else None

    course_task_numbers = {}
    try:
        if all_courses:
            course_ids = [c.id for c in all_courses]
            rows = (
                CourseTaskTemplate.query.filter(CourseTaskTemplate.course_id.in_(course_ids))
                .order_by(CourseTaskTemplate.course_id, CourseTaskTemplate.task_number)
                .with_entities(CourseTaskTemplate.course_id, CourseTaskTemplate.task_number)
                .all()
            )
            for cid, tnum in rows:
                key = str(cid)
                course_task_numbers.setdefault(key, []).append(tnum)
    except Exception as e:
        logger.warning(f'course_task_numbers for generator: {e}')
        course_task_numbers = {}

    bank_page = max(1, request.args.get('bank_page', type=int) or 1)
    bank_per_page = min(100, max(10, request.args.get('bank_per_page', type=int) or 25))
    bank_filter_course_id = request.args.get('bank_course_id', type=int)
    bank_filter_task_number = request.args.get('bank_task_number', type=int)
    bank_filter_task_id = request.args.get('bank_task_id', type=int)
    bank_origin_filter = (request.args.get('bank_origin_filter') or '').strip()
    if bank_origin_filter not in ('author', 'manual', 'other'):
        bank_origin_filter = ''
    bank_filter_difficulty = request.args.get('bank_difficulty', type=int)
    if bank_filter_difficulty not in (None, 1, 2, 3):
        bank_filter_difficulty = None
    bank_only_manual = request.args.get('bank_only_manual', type=int) == 1
    bank_show_inactive = request.args.get('bank_show_inactive', type=int) == 1
    bank_open = request.args.get('bank_open', type=int) == 1
    bank_panel_open = bank_open or bool(
        bank_filter_course_id or bank_filter_task_number or bank_filter_task_id
        or bank_only_manual or bank_show_inactive or bank_page > 1
        or bank_origin_filter or bank_filter_difficulty
    )
    gen_tab_arg = (request.args.get('gen_tab') or '').strip().lower()
    if gen_tab_arg in ('stream', 'manual', 'bank'):
        initial_gen_tab = gen_tab_arg
    else:
        initial_gen_tab = 'bank' if bank_panel_open else 'stream'

    bank_tasks = []
    bank_total = 0
    bank_pagination = []
    assignment_task_ids = set()
    selected_task_ids = {int(tid) for tid in current_task_ids if tid is not None}
    if return_edit:
        try:
            assignment = Assignment.query.get(return_edit)
            if assignment:
                assignment_task_ids = {
                    int(r[0]) for r in AssignmentTask.query.filter_by(assignment_id=assignment.assignment_id)
                    .with_entities(AssignmentTask.task_id).all() if r and r[0] is not None
                }
        except Exception as ex:
            logger.warning(f'assignment target enrichment failed: {ex}')
            assignment_task_ids = set()
    if bank_panel_open or initial_gen_tab == 'bank':
        try:
            bq = Tasks.query.options(
                joinedload(Tasks.course),
                joinedload(Tasks.task_solution),
            )
            # Поиск по внутреннему ID — однозначен: не сужаем программой/номером (иначе «нет записей» при несовпадении курса).
            if bank_filter_task_id:
                bq = bq.filter(Tasks.task_id == bank_filter_task_id)
            else:
                target_course_id = bank_filter_course_id or exam_course_id
                if target_course_id and Tasks.query.filter(Tasks.course_id == target_course_id).first():
                    bq = bq.filter(Tasks.course_id == target_course_id)
                if bank_filter_task_number:
                    bq = bq.filter(Tasks.task_number == bank_filter_task_number)
                if bank_filter_difficulty is not None:
                    bq = bq.filter(Tasks.difficulty_level == int(bank_filter_difficulty))
                if bank_origin_filter == 'author':
                    bq = bq.filter(Tasks.kege_source_tag == 'Авторские')
                elif bank_origin_filter == 'manual':
                    bq = bq.filter(Tasks.bank_origin == 'manual')
                elif bank_origin_filter == 'other':
                    bq = bq.filter(
                        or_(Tasks.bank_origin.is_(None), Tasks.bank_origin != 'manual'),
                        or_(Tasks.kege_source_tag.is_(None), Tasks.kege_source_tag != 'Авторские'),
                    )
            if bank_only_manual and not bank_filter_task_id:
                bq = bq.filter(Tasks.bank_origin == 'manual')
            if not bank_filter_task_id and not (bank_show_inactive and _can_view_inactive_queue()):
                bq = bq.filter(
                    Tasks.is_active.is_(True),
                    or_(Tasks.ingest_status.is_(None), Tasks.ingest_status.notin_(_EXCLUDED_BANK_INGEST_STATUSES)),
                )
            bank_official_filter = (request.args.get('official_filter') or 'all').strip().lower()
            if bank_official_filter == 'official':
                bq = bq.filter(Tasks.is_official.is_(True))
            elif bank_official_filter == 'unofficial':
                bq = bq.filter(Tasks.is_official.is_(False))
            bank_sort = (request.args.get('sort') or '').strip().lower()
            if bank_sort == 'recent':
                bq = bq.order_by(Tasks.task_id.desc())
            else:
                bq = _apply_default_bank_order(bq)
            bank_total = bq.count()
            bank_tasks = bq.offset((bank_page - 1) * bank_per_page).limit(bank_per_page).all()
            mmr_map = _mmr_by_task_number(
                target_user_id,
                [t.task_number for t in bank_tasks if t.task_number is not None],
            )
            for t in bank_tasks:
                t.bank_target_already_added = None
                t.difficulty_label_ru = _difficulty_label_ru(t)
                t.student_task_mmr = mmr_map.get(int(t.task_number)) if t.task_number is not None else None
                if return_edit:
                    t.bank_target_already_added = int(t.task_id) in assignment_task_ids
                elif recipient_ids:
                    t.bank_target_already_added = int(t.task_id) in selected_task_ids
            if lesson_id or template_id:
                try:
                    _le_ids, _tpl_ids = _picker_target_sets(lesson_id, template_id, assignment_type)
                    for t in bank_tasks:
                        t.bank_target_already_added = _picker_fully_added(
                            t.task_id,
                            lesson_id,
                            template_id,
                            assignment_type,
                            _le_ids,
                            _tpl_ids,
                        )
                except Exception as ex:
                    logger.warning(f'bank_target status enrichment failed: {ex}')
            bank_pages_total = max(1, (bank_total + bank_per_page - 1) // bank_per_page)
            for p in range(1, bank_pages_total + 1):
                bank_pagination.append({
                    'page': p,
                    'url': _task_generator_page_url(
                        lesson_id=lesson_id,
                        assignment_type=assignment_type,
                        template_id=template_id,
                        exam_course_id=exam_course_id,
                        recipient_ids=recipient_ids,
                        task_ids=current_task_ids,
                        bank_page=p,
                        bank_per_page=bank_per_page,
                        bank_course_id=bank_filter_course_id,
                        bank_task_number=bank_filter_task_number,
                        bank_task_id=bank_filter_task_id,
                        bank_origin_filter=bank_origin_filter or None,
                        bank_difficulty=bank_filter_difficulty,
                        bank_only_manual=bank_only_manual,
                        bank_open=True,
                        bank_show_inactive=bank_show_inactive,
                        return_edit=return_edit,
                    ),
                    'current': p == bank_page,
                })
        except Exception as e:
            logger.warning(f'bank panel query failed (schema?): {e}')
            bank_tasks = []
            bank_total = 0
            bank_pagination = []

    return render_template('sandbox/task_generator.html',
                           selection_form=selection_form,
                           reset_form=reset_form,
                           search_form=search_form,
                           lesson=lesson,
                           student=student,
                           lesson_id=lesson_id,
                           assignment_id=assignment_id,
                           assignment_type=assignment_type,
                           template_id=template_id,
                           seed_task=seed_task,
                           seed_task_payload=_task_to_payload(seed_task, target_user_id=target_user_id) if seed_task else None,
                           generator_recipient_ids=recipient_ids,
                           bank_selected_task_ids=current_task_ids,
                           bank_selected_task_meta=bank_selected_task_meta,
                           exam_course_id=exam_course_id,
                           all_courses=all_courses,
                           active_course=active_course,
                           course_task_numbers=course_task_numbers,
                           bank_tasks=bank_tasks,
                           bank_total=bank_total,
                           bank_page=bank_page,
                           bank_per_page=bank_per_page,
                           bank_filter_course_id=bank_filter_course_id,
                           bank_filter_task_number=bank_filter_task_number,
                           bank_filter_task_id=bank_filter_task_id,
                           bank_origin_filter=bank_origin_filter,
                           bank_filter_difficulty=bank_filter_difficulty,
                           return_edit=return_edit,
                           bank_only_manual=bank_only_manual,
                           bank_show_inactive=bank_show_inactive,
                           bank_panel_open=bank_panel_open,
                           bank_pagination=bank_pagination,
                           initial_gen_tab=initial_gen_tab)


def _lesson_tag(lesson_id: int, assignment_type: str) -> str:
    return f"lesson:{lesson_id}:{assignment_type}"


def _get_triplet_task_ids(task: Tasks):
    """Для заданий 19–21 с task_group_id возвращает [task_id_19, task_id_20, task_id_21] по порядку."""
    if not task or not getattr(task, 'task_group_id', None):
        return None
    try:
        trio = Tasks.query.filter(
            Tasks.task_group_id == task.task_group_id,
            Tasks.task_number.in_([19, 20, 21])
        ).order_by(Tasks.task_number).all()
        if len(trio) != 3:
            return None
        return [t.task_id for t in trio]
    except Exception:
        return None


def _purge_task_dependencies(task_id: int) -> None:
    """
    Удаляет/отвязывает все ссылки на задание перед удалением строки Tasks.
    Вызывать внутри одной транзакции с последующим db.session.delete(task).
    """
    db.session.execute(delete(task_topics).where(task_topics.c.task_id == task_id))
    UsageHistory.query.filter_by(task_fk=task_id).delete(synchronize_session=False)
    SkippedTasks.query.filter_by(task_fk=task_id).delete(synchronize_session=False)
    BlacklistTasks.query.filter_by(task_fk=task_id).delete(synchronize_session=False)
    for lt in LessonTask.query.filter_by(task_id=task_id).all():
        db.session.delete(lt)
    from app.assignments.routes import _safe_delete_assignment_task
    for at in AssignmentTask.query.filter_by(task_id=task_id).all():
        _safe_delete_assignment_task(at)
    TaskReview.query.filter_by(task_id=task_id).delete(synchronize_session=False)
    TaskSolution.query.filter_by(task_id=task_id).delete(synchronize_session=False)
    StudentTaskSeen.query.filter_by(task_id=task_id).delete(synchronize_session=False)
    TrainerSession.query.filter_by(task_id=task_id).update(
        {'task_id': None}, synchronize_session=False
    )
    TrainerLlmLog.query.filter_by(task_id=task_id).update(
        {'task_id': None}, synchronize_session=False
    )
    AnalyticsEvent.query.filter_by(task_id=task_id).update(
        {'task_id': None}, synchronize_session=False
    )


def _task_to_payload(task: Tasks, target_user_id: int | None = None):
    if not task:
        return None
    payload = {
        'task_id': task.task_id,
        'task_number': None if getattr(task, 'bank_category', 'exam') == 'python_practice' else task.task_number,
        'bank_category': getattr(task, 'bank_category', 'exam'),
        'site_task_id': task.site_task_id,
        'source_url': task.source_url,
        'content_html': prepare_task_content_html(normalize_task_content_assets(task.content_html or '', task.attached_files, task.source_url)),
        'answer': task.answer,
        'attached_files': normalize_task_attachments(task.attached_files),
        'bank_origin': task.bank_origin,
        'is_official': bool(getattr(task, 'is_official', True)),
        'official_note': getattr(task, 'official_note', None),
        'starter_code': task.starter_code,
        'kege_source_tag': task.kege_source_tag,
        'kege_difficulty_tier': task.kege_difficulty_tier,
        'kege_tier_label_ru': task.kege_tier_label_ru,
        'difficulty_label_ru': _difficulty_label_ru(task),
        'student_task_mmr': None if getattr(task, 'bank_category', 'exam') == 'python_practice' else _get_user_task_mmr(target_user_id, task.task_number),
        'answer_spec': task.answer_spec,
        'answer_needs_verification': isinstance(task.answer_spec, dict) and task.answer_spec.get('source_answer_verified') is False,
        'hints': task.hints,
        'max_score': task.max_score or 1,
        'difficulty_level': task.difficulty_level,
        'solution': getattr(TaskSolution.query.filter_by(task_id=task.task_id).first(), 'solution_text', None),
        'course_id': task.course_id,
        'can_edit': bool((task.bank_origin == 'manual' and task.created_by_id == getattr(current_user, 'id', None)) or getattr(current_user, 'is_creator', lambda: False)() or getattr(current_user, 'is_admin', lambda: False)()),
    }
    from app.utils.kege_triple import is_kege_triple_task, parse_triple_answer
    if is_kege_triple_task(task):
        payload['is_triple_19_21'] = True
        payload['task_number_display'] = '19–21'
        payload['triple_answers'] = parse_triple_answer(task.answer)
        payload['max_score'] = 3
    else:
        payload['is_triple_19_21'] = False
    triplet_ids = _get_triplet_task_ids(task)
    if triplet_ids:
        payload['is_triplet_19_21'] = True
        payload['triplet_task_ids'] = triplet_ids
        try:
            trio_tasks = Tasks.query.filter(Tasks.task_id.in_(triplet_ids)).order_by(Tasks.task_number).all()
            payload['triplet_answers'] = [t.answer or '' for t in trio_tasks]
        except Exception:
            payload['triplet_answers'] = [task.answer or '', '', '']
    return payload


def _attach_task_to_template(task_id: int, template_id: int | None) -> bool:
    """Добавить задачу в шаблон, если ее там нет."""
    if not template_id:
        return False
    template = TaskTemplate.query.get(template_id)
    if not template:
        return False
    existing = TemplateTask.query.filter_by(template_id=template_id, task_id=task_id).first()
    if existing:
        return False
    max_order = db.session.query(db.func.max(TemplateTask.order)).filter_by(template_id=template_id).scalar() or 0
    db.session.add(TemplateTask(template_id=template_id, task_id=task_id, order=max_order + 1))
    return True


def _attach_task_to_lesson(task_id: int, lesson: Lesson, assignment_type: str) -> bool:
    """Добавить задачу в урок, если ее там нет."""
    if not lesson:
        return False
    existing = LessonTask.query.filter_by(lesson_id=lesson.lesson_id, task_id=task_id).first()
    if existing:
        return False
    db.session.add(LessonTask(lesson_id=lesson.lesson_id, task_id=task_id, assignment_type=assignment_type))
    if assignment_type == 'homework':
        lesson.homework_status = 'assigned_not_done' if lesson.lesson_type != 'introductory' else 'not_assigned'
        lesson.homework_result_percent = None
        lesson.homework_result_notes = None
    return True


def _picker_target_sets(lesson_id: int | None, template_id: int | None, assignment_type: str):
    """Множества task_id, уже привязанных к уроку (с типом работы) и/или шаблону."""
    lesson_ids: set[int] = set()
    template_ids: set[int] = set()
    if lesson_id:
        lesson_ids = {
            r[0]
            for r in LessonTask.query.filter_by(
                lesson_id=lesson_id, assignment_type=assignment_type
            ).with_entities(LessonTask.task_id).all()
        }
    if template_id:
        template_ids = {
            r[0]
            for r in TemplateTask.query.filter_by(template_id=template_id).with_entities(TemplateTask.task_id).all()
        }
    return lesson_ids, template_ids


def _picker_fully_added(
    task_id: int,
    lesson_id: int | None,
    template_id: int | None,
    assignment_type: str,
    lesson_ids: set[int],
    template_ids: set[int],
) -> bool:
    """Все активные цели уже содержат task_id."""
    has_lesson = lesson_id is not None
    has_template = template_id is not None
    if not has_lesson and not has_template:
        return False
    if has_lesson:
        in_lesson = task_id in lesson_ids
        if not has_template:
            return in_lesson
        return in_lesson and (task_id in template_ids)
    return task_id in template_ids


def _stream_accept_tasks_bundle(
    task_ids_for_action: list,
    *,
    lesson_id: int | None,
    template_id: int | None,
    assignment_type: str,
) -> tuple[str | None, tuple | None]:
    """
    Та же логика «принять», что в generator_stream_act (шаблон, затем урок либо record_usage).
    Возвращает (message, None) или (None, (http_code, json_response)).
    """
    message = None
    if template_id:
        template = TaskTemplate.query.get(template_id)
        if not template:
            return None, (404, jsonify({'success': False, 'error': 'Шаблон не найден'}))
        max_order = db.session.query(db.func.max(TemplateTask.order)).filter_by(template_id=template_id).scalar() or 0
        for tid in task_ids_for_action:
            existing = TemplateTask.query.filter_by(template_id=template_id, task_id=tid).first()
            if not existing:
                db.session.add(TemplateTask(template_id=template_id, task_id=tid, order=max_order + 1))
                max_order += 1
        db.session.commit()

    if lesson_id:
        lesson = Lesson.query.get(lesson_id)
        if not lesson:
            return None, (404, jsonify({'success': False, 'error': 'Урок не найден'}))
        added_task_ids = []
        for tid in task_ids_for_action:
            existing = LessonTask.query.filter_by(lesson_id=lesson_id, task_id=tid).first()
            if not existing:
                db.session.add(LessonTask(lesson_id=lesson_id, task_id=tid, assignment_type=assignment_type))
                added_task_ids.append(tid)
        if assignment_type == 'homework':
            lesson.homework_status = 'assigned_not_done' if lesson.lesson_type != 'introductory' else 'not_assigned'
            lesson.homework_result_percent = None
            lesson.homework_result_notes = None

        if added_task_ids and lesson.student:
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
                task_ids=added_task_ids,
                link_url=link_url,
            )

        db.session.commit()
        if added_task_ids:
            try:
                from app.lessons.lesson_socket import emit_lesson_tasks_updated
                emit_lesson_tasks_updated(lesson_id, assignment_type or 'homework')
            except Exception:
                pass
        message = (
            f"{'Задание' if len(added_task_ids) == 1 else 'Задания'} добавлено в урок."
            if added_task_ids
            else 'Задания уже в уроке.'
        )
    else:
        record_usage(task_ids_for_action)
        message = 'Задание принято.' if len(task_ids_for_action) == 1 else 'Тройка заданий 19–21 принята.'

    return message, None


@task_generator_bp.route('/task-generator/bank/picker/list', methods=['POST', 'GET'])
@task_generator_bp.route('/api/task_generator/bank_list', methods=['POST', 'GET'])
@task_generator_bp.route('/sandbox/api/task_generator/bank_list', methods=['POST', 'GET'])
@login_required
def task_generator_bank_picker_list():
    """Список заданий из банка с пометкой «уже в цели / ещё нет» (урок и/или шаблон)."""
    _require_manual_task_create_access()
    data = request.get_json(silent=True) or request.args.to_dict() or {}

    assignment_type = (data.get('assignment_type') or 'homework').strip()
    if assignment_type not in ('homework', 'classwork', 'exam'):
        assignment_type = 'homework'

    try:
        lesson_id = int(data['lesson_id']) if data.get('lesson_id') not in (None, '', False) else None
    except (TypeError, ValueError, KeyError):
        lesson_id = None
    try:
        template_id = int(data['template_id']) if data.get('template_id') not in (None, '', False) else None
    except (TypeError, ValueError, KeyError):
        template_id = None
    try:
        assignment_id = int(data['assignment_id']) if data.get('assignment_id') not in (None, '', False) else None
    except (TypeError, ValueError, KeyError):
        assignment_id = None

    try:
        exam_course_id = int(data['exam_course_id']) if data.get('exam_course_id') not in (None, '', False) else None
    except (TypeError, ValueError, KeyError):
        exam_course_id = None

    try:
        selected_task_id = int(data['task_id']) if data.get('task_id') not in (None, '', False) else None
    except (TypeError, ValueError, KeyError):
        selected_task_id = None

    task_number = data.get('task_number') or data.get('task_type')
    try:
        task_number = int(task_number) if task_number not in (None, '', False, 'all') else None
    except (TypeError, ValueError):
        task_number = None

    difficulty = data.get('difficulty') or data.get('bank_difficulty')
    try:
        difficulty = int(difficulty) if difficulty not in (None, '', False, 'all') else None
    except (TypeError, ValueError):
        difficulty = None

    search_query = (data.get('search_query') or data.get('q') or '').strip()
    only_my = str(data.get('only_my') or '').lower() in ('true', '1', 'yes')
    include_imported = str(data.get('include_imported') or '').lower() in ('true', '1', 'yes')
    bank_category = str(data.get('bank_category', 'exam') or 'exam').strip()
    if bank_category not in ('all', 'exam', 'python_practice'):
        bank_category = 'exam'

    page = max(1, int(data.get('page', 1) or 1))
    per_page = min(100, max(5, int(data.get('per_page', 12) or 12)))
    recipient_ids = data.get('recipient_ids') or []
    if isinstance(recipient_ids, str):
        recipient_ids = recipient_ids.split(',')
    if not isinstance(recipient_ids, list):
        recipient_ids = []
    parsed_recipient_ids = set()
    for recipient_id in recipient_ids:
        try:
            parsed_recipient_ids.add(int(recipient_id))
        except (TypeError, ValueError):
            continue
    target_student_ids = parsed_recipient_ids
    if lesson_id:
        target_lesson = Lesson.query.get(lesson_id)
        if target_lesson and target_lesson.student_id:
            target_student_ids.add(int(target_lesson.student_id))
    if assignment_id:
        target_assignment = Assignment.query.get(assignment_id)
        if target_assignment:
            target_student_ids.update(
                int(submission.student_id)
                for submission in (target_assignment.submissions or [])
                if submission.student_id is not None
            )
            if target_assignment.lesson and target_assignment.lesson.student_id:
                target_student_ids.add(int(target_assignment.lesson.student_id))
    target_user_id = _resolve_target_user_id(lesson_id=lesson_id, recipient_ids=recipient_ids)

    lesson_ids, template_ids = _picker_target_sets(lesson_id, template_id, assignment_type)

    from app.utils.python_bank_import import foundations_metadata
    from app.utils.python_ege_curriculum_import import curriculum_metadata
    from app.utils.python_practice_bank import python_bank_metadata
    python_thematic = python_bank_metadata()
    thematic = {**foundations_metadata(), **curriculum_metadata(), **python_thematic}
    bq = Tasks.query.options(joinedload(Tasks.course), joinedload(Tasks.created_by))
    show_inactive = str(data.get('show_inactive') or data.get('include_inactive') or '').lower() in ('true', '1', 'yes')
    if show_inactive and _can_view_inactive_queue():
        # Явный админский/модераторский режим просмотра очереди неактивных задач.
        pass
    else:
        bq = bq.filter(
            Tasks.is_active.is_(True),
            or_(Tasks.ingest_status.is_(None), Tasks.ingest_status.notin_(_EXCLUDED_BANK_INGEST_STATUSES)),
        )
    if selected_task_id is not None:
        bq = bq.filter(Tasks.task_id == selected_task_id)
    raw_bank_cat = data.get('bank_category')
    synthetic_draft_authors = _synthetic_adaptive_draft_author_ids()
    if raw_bank_cat and raw_bank_cat in ('exam', 'python_practice'):
        bq = bq.filter(Tasks.bank_category == raw_bank_cat)
    elif not exam_course_id and bank_category in ('exam', 'python_practice'):
        if bank_category == 'exam' and synthetic_draft_authors:
            bq = bq.filter(or_(
                Tasks.bank_category == bank_category,
                and_(
                    Tasks.bank_category == 'synthetic_adaptive_draft',
                    Tasks.source_key.like('boostudy.synthetic.adaptive-v1/%'),
                    Tasks.created_by_id.in_(synthetic_draft_authors),
                ),
            ))
        else:
            bq = bq.filter(Tasks.bank_category == bank_category)
    elif bank_category == 'all':
        if synthetic_draft_authors:
            bq = bq.filter(or_(
                Tasks.bank_category != 'synthetic_adaptive_draft',
                and_(
                    Tasks.source_key.like('boostudy.synthetic.adaptive-v1/%'),
                    Tasks.created_by_id.in_(synthetic_draft_authors),
                ),
            ))
        else:
            bq = bq.filter(Tasks.bank_category != 'synthetic_adaptive_draft')

    if exam_course_id:
        bq = bq.filter(Tasks.course_id == exam_course_id)
    module = (data.get('module') or '').strip()
    if module:
        bq = bq.filter(Tasks.source_prototype.in_([key for key, meta in thematic.items() if meta['module'] == module]))
    if task_number is not None:
        bq = bq.filter(Tasks.task_number == task_number)
    if difficulty is not None:
        bq = bq.filter(Tasks.difficulty_level == difficulty)
    if search_query:
        matched_keys = [key for key, meta in thematic.items() if search_query.casefold() in (meta['title'] + ' ' + meta['module'] + ' ' + meta.get('lesson', '')).casefold()]
        bq = bq.filter(or_(Tasks.content_html.ilike(f'%{search_query}%'), Tasks.source_prototype.in_(matched_keys)))
    if only_my:
        bq = bq.filter(Tasks.bank_origin == 'manual', Tasks.created_by_id == current_user.id)
    elif not (getattr(current_user, 'is_creator', lambda: False)() or getattr(current_user, 'is_admin', lambda: False)()):
        bq = bq.filter(
            or_(
                Tasks.bank_origin != 'manual',
                Tasks.bank_origin.is_(None),
                Tasks.created_by_id == current_user.id,
            )
        )
    only_bookmarked = str(data.get('only_bookmarked') or '').lower() in ('true', '1', 'yes')
    if only_bookmarked:
        bq = bq.join(TaskBookmark, TaskBookmark.task_id == Tasks.task_id).filter(TaskBookmark.user_id == current_user.id)

    official_filter = (data.get('official_filter') or 'all').strip().lower()
    if official_filter == 'official':
        bq = bq.filter(Tasks.is_official.is_(True))
    elif official_filter == 'unofficial':
        bq = bq.filter(Tasks.is_official.is_(False))

    exposure_filter = (data.get('exposure_filter') or '').strip().lower()
    if exposure_filter and target_student_ids:
        active_blocked_subquery = (
            db.session.query(StudentTaskSeen.task_id)
            .filter(
                StudentTaskSeen.student_id.in_(target_student_ids),
                _active_exposure_filter(),
            )
        )
        seen_history_subquery = (
            db.session.query(StudentTaskSeen.task_id)
            .filter(
                StudentTaskSeen.student_id.in_(target_student_ids),
                or_(
                    StudentTaskSeen.normal_use_count > 0,
                    StudentTaskSeen.error_review_count > 0,
                ),
            )
        )
        if exposure_filter == 'new':
            bq = bq.filter(Tasks.task_id.notin_(active_blocked_subquery))
        elif exposure_filter == 'blocked':
            bq = bq.filter(Tasks.task_id.in_(active_blocked_subquery))
        elif exposure_filter == 'seen':
            bq = bq.filter(Tasks.task_id.in_(seen_history_subquery))

    raw_sort = (data.get('sort') or '').strip().lower()
    sort = raw_sort or ('number_asc' if (exam_course_id and task_number is None) else 'default')
    if sort == 'number_asc':
        bq = bq.order_by(Tasks.task_number.asc(), Tasks.task_id.asc())
    elif sort == 'difficulty_asc':
        bq = bq.order_by(Tasks.difficulty_level.asc(), Tasks.task_id.asc())
    elif sort == 'difficulty_desc':
        bq = bq.order_by(Tasks.difficulty_level.desc(), Tasks.task_id.asc())
    elif sort == 'recent':
        bq = bq.order_by(Tasks.task_id.desc())
    else:
        bq = _apply_default_bank_order(bq)

    total = bq.count()
    rows = bq.offset((page - 1) * per_page).limit(per_page).all()

    exposures_by_pair = {}
    student_names_map = {}
    if target_student_ids and rows:
        st_rows = Student.query.filter(Student.student_id.in_(target_student_ids)).all()
        student_names_map = {s.student_id: (s.name or f"Ученик #{s.student_id}") for s in st_rows}
    if target_student_ids and rows:
        exposures = StudentTaskSeen.query.filter(
            StudentTaskSeen.student_id.in_(target_student_ids),
            StudentTaskSeen.task_id.in_([row.task_id for row in rows]),
        ).all()
        exposures_by_pair = {(row.student_id, row.task_id): row for row in exposures}
    from app.task_bank.exposure import exposure_state_for_row

    # Batch query bookmarks and usage counts
    bookmarked_ids = set()
    if current_user and current_user.is_authenticated and rows:
        bms = TaskBookmark.query.filter(
            TaskBookmark.user_id == current_user.id,
            TaskBookmark.task_id.in_([row.task_id for row in rows])
        ).all()
        bookmarked_ids = {b.task_id for b in bms}

    usage_counts = {}
    if rows:
        try:
            uc_rows = db.session.query(
                AssignmentTask.task_id, func.count(AssignmentTask.assignment_task_id)
            ).filter(
                AssignmentTask.task_id.in_([row.task_id for row in rows])
            ).group_by(AssignmentTask.task_id).all()
            usage_counts = {r[0]: r[1] for r in uc_rows}
        except Exception as ex:
            logger.warning(f"Error querying usage counts: {ex}")
            usage_counts = {}

    months_ru = ['', 'янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек']

    items = []
    for t in rows:
        tid = t.task_id
        fully = _picker_fully_added(tid, lesson_id, template_id, assignment_type, lesson_ids, template_ids)
        recipient_states = []
        by_student = []
        for student_id in target_student_ids:
            st = exposure_state_for_row(exposures_by_pair.get((student_id, tid)))
            recipient_states.append(st)
            st_name = student_names_map.get(student_id, f"Ученик #{student_id}")
            status_label = 'В работе' if st.get('blocked') else ('Решалось ранее' if st.get('seen_before') else 'Не отправлялось')
            by_student.append({
                'student_id': student_id,
                'student_name': st_name,
                'blocked': bool(st.get('blocked')),
                'seen_before': bool(st.get('seen_before')),
                'expired': bool(st.get('expired')),
                'active_until': st['active_until'].isoformat() if st.get('active_until') else None,
                'status_label': status_label,
            })
        blocked_states = [state for state in recipient_states if state['blocked']]
        active_until = max((state['active_until'] for state in blocked_states), default=None)

        dt = getattr(t, 'updated_at', None) or getattr(t, 'created_at', None) or getattr(t, 'last_scraped', None)
        if dt:
            updated_at_formatted = f"{dt.day} {months_ru[dt.month]} {dt.year}"
        else:
            updated_at_formatted = "Недавно"

        items.append({
            'task_id': tid,
            'course_id': getattr(t, 'course_id', None),
            'bank_category': getattr(t, 'bank_category', 'exam'),
            'task_number': None if getattr(t, 'bank_category', 'exam') == 'python_practice' else getattr(t, 'task_number', 1),
            'is_active': bool(getattr(t, 'is_active', True)),
            'source_name': getattr(t, 'source_name', None),
            'source_year': getattr(t, 'source_year', None),
            'exam_year': getattr(t, 'exam_year', None),
            'prototype_status': getattr(t, 'prototype_status', None),
            'ingest_status': getattr(t, 'ingest_status', None),
            'answer_needs_verification': isinstance(t.answer_spec, dict) and t.answer_spec.get('source_answer_verified') is False,
            'course_title': (t.course.title if getattr(t, 'course', None) else ('Программирование на Python' if getattr(t, 'bank_category', 'exam') == 'python_practice' else None)),
            'bank_origin': getattr(t, 'bank_origin', None),
            'kege_source_tag': getattr(t, 'kege_source_tag', None),
            'kege_difficulty_tier': getattr(t, 'kege_difficulty_tier', None),
            'kege_tier_label_ru': getattr(t, 'kege_tier_label_ru', None),
            'difficulty_label_ru': _difficulty_label_ru(t),
            'difficulty_level': getattr(t, 'difficulty_level', 2) or 2,
            'answer': getattr(t, 'answer', '') or '',
            'answer_spec': getattr(t, 'answer_spec', None) or {},
            'hints': getattr(t, 'hints', None) or [],
            'starter_code': getattr(t, 'starter_code', '') or '',
            'solution': (getattr(getattr(t, 'task_solution', None), 'solution_text', None) or ''),
            'max_score': getattr(t, 'max_score', 1) or 1,
            'author_name': (getattr(getattr(t, 'created_by', None), 'full_name', None) or 'Автор'),
            'source': ' · '.join(filter(None, (
                getattr(t, 'source_name', None) or getattr(t, 'source_url', None) or 'Банк задач',
                str(t.source_year) if t.source_year else None,
            ))),
            'topic': thematic.get(t.source_prototype, {}).get('module') or (f"Задание №{t.task_number}" if t.task_number else 'Без номера задания'),
            'title': thematic.get(t.source_prototype, {}).get('title') or (f"Задание №{t.task_number}" if t.task_number else 'Номер не размечен'),
            'attached_files': normalize_task_attachments(getattr(t, 'attached_files', None)),
            'can_manage': bool(getattr(current_user, 'is_creator', lambda: False)() or getattr(current_user, 'is_admin', lambda: False)()),
            'can_edit': bool((getattr(t, 'bank_origin', None) == 'manual' and getattr(t, 'created_by_id', None) == current_user.id) or getattr(current_user, 'is_creator', lambda: False)() or getattr(current_user, 'is_admin', lambda: False)()),
            'student_task_mmr': None if getattr(t, 'bank_category', 'exam') == 'python_practice' else _get_user_task_mmr(target_user_id, getattr(t, 'task_number', None)),
            'content_html': prepare_task_content_html(normalize_task_content_assets(getattr(t, 'content_html', '') or '', getattr(t, 'attached_files', None), getattr(t, 'source_url', None))),
            'already_added': fully,
            'is_official': bool(getattr(t, 'is_official', True)),
            'official_note': getattr(t, 'official_note', None),
            'is_bookmarked': (tid in bookmarked_ids),
            'usage_count': usage_counts.get(tid, 0),
            'updated_at_formatted': updated_at_formatted,
            'test_cases': getattr(getattr(t, 'code_test_suite', None), 'test_cases', None) or [],
            'student_exposure': {
                'blocked': bool(blocked_states),
                'previously_used': any(state['seen_before'] for state in recipient_states),
                'expired': any(state['expired'] for state in recipient_states),
                'active_until': active_until.isoformat() if active_until else None,
                'recipient_count': len(target_student_ids),
                'by_student': by_student,
            } if target_student_ids else None,
        })

    stats = {
        'total': Tasks.query.filter(Tasks.is_active.is_(True)).count(),
        'my_tasks': Tasks.query.filter(Tasks.is_active.is_(True), Tasks.bank_origin == 'manual', Tasks.created_by_id == current_user.id).count() if current_user.is_authenticated else 0,
        'bookmarked': TaskBookmark.query.filter(TaskBookmark.user_id == current_user.id).count() if current_user.is_authenticated else 0,
    }

    return jsonify({
        'success': True,
        'items': items,
        'tasks': items,
        'total': total,
        'page': page,
        'per_page': per_page,
        'stats': stats,
        'courses': [{'id': course.id, 'title': course.title, 'slug': course.slug} for course in Course.query.filter_by(is_active=True).order_by(Course.title).all()],
        'modules': list(dict.fromkeys(
            meta['module']
            for key, meta in thematic.items()
            if (bank_category == 'python_practice' and key.startswith('python_topic_'))
            or (bank_category == 'exam' and not key.startswith('python_topic_'))
            or bank_category == 'all'
        )),
        'bank_category': bank_category,
    }), 200


@task_generator_bp.route('/task-generator/bank/picker/add', methods=['POST'])
@login_required
def task_generator_bank_picker_add():
    """Добавить задание из банка в урок/шаблон (как «Принять» в потоке)."""
    _require_task_generator_access()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Ожидается JSON'}), 400

    try:
        task_id = int(data.get('task_id'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'task_id обязателен'}), 400

    assignment_type = (data.get('assignment_type') or 'homework').strip()
    if assignment_type not in ('homework', 'classwork', 'exam'):
        assignment_type = 'homework'

    try:
        lesson_id = int(data['lesson_id']) if data.get('lesson_id') not in (None, '', False) else None
    except (TypeError, ValueError):
        lesson_id = None
    try:
        template_id = int(data['template_id']) if data.get('template_id') not in (None, '', False) else None
    except (TypeError, ValueError):
        template_id = None

    try:
        assignment_id = int(data['assignment_id']) if data.get('assignment_id') not in (None, '', False) else (int(data['assignmentId']) if data.get('assignmentId') not in (None, '', False) else None)
    except (TypeError, ValueError):
        assignment_id = None

    if not lesson_id and not template_id and not assignment_id:
        return jsonify({'success': False, 'error': 'Укажите урок, шаблон или работу'}), 400

    task = Tasks.query.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': 'Задание не найдено'}), 404

    task_ids_for_action = [task_id]
    try:
        triplet_ids = _get_triplet_task_ids(task)
        if triplet_ids:
            task_ids_for_action = triplet_ids
    except Exception:
        pass

    lesson_ids, template_ids = _picker_target_sets(lesson_id, template_id, assignment_type)
    if all(
        _picker_fully_added(tid, lesson_id, template_id, assignment_type, lesson_ids, template_ids)
        for tid in task_ids_for_action
    ):
        return jsonify({'success': False, 'error': 'Задание (или вся тройка 19–21) уже добавлено по всем целям'}), 400

    target_student_ids = set()
    if lesson_id:
        lesson = Lesson.query.get(lesson_id)
        if lesson and lesson.student_id:
            target_student_ids.add(int(lesson.student_id))
    if assignment_id:
        assignment = Assignment.query.get(assignment_id)
        if assignment:
            target_student_ids.update(
                int(submission.student_id)
                for submission in (assignment.submissions or [])
                if submission.student_id is not None
            )
            if assignment.lesson and assignment.lesson.student_id:
                target_student_ids.add(int(assignment.lesson.student_id))
    if target_student_ids:
        from app.task_bank.exposure import TaskExposureConflict, assert_tasks_available
        try:
            assert_tasks_available(db.session, target_student_ids, task_ids_for_action)
        except TaskExposureConflict as exc:
            return jsonify({'success': False, 'error': str(exc)}), 409

    try:
        if assignment_id:
            from core.db_models import AssignmentTask
            max_order = db.session.query(db.func.max(AssignmentTask.order_index)).filter_by(assignment_id=assignment_id).scalar() or 0
            for tid in task_ids_for_action:
                existing = AssignmentTask.query.filter_by(assignment_id=assignment_id, task_id=tid).first()
                if not existing:
                    db.session.add(AssignmentTask(assignment_id=assignment_id, task_id=tid, order_index=max_order + 1))
                    max_order += 1
            db.session.commit()
            message = 'Задание добавлено в создаваемую работу.'
        else:
            message, err = _stream_accept_tasks_bundle(
                task_ids_for_action,
                lesson_id=lesson_id,
                template_id=template_id,
                assignment_type=assignment_type,
            )
            if err:
                return err[1], err[0]
    except Exception as e:
        db.session.rollback()
        from app.task_bank.exposure import TaskExposureConflict
        if isinstance(e, TaskExposureConflict):
            return jsonify({'success': False, 'error': str(e)}), 409
        logger.exception('task_generator_bank_picker_add failed')
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

    audit_logger.log(
        action='bank_picker_add',
        entity='Task',
        entity_id=task_id,
        status='success',
        metadata={'lesson_id': lesson_id, 'template_id': template_id, 'assignment_type': assignment_type},
    )

    return jsonify({'success': True, 'message': message}), 200


@task_generator_bp.route('/task-generator/bank/structure', methods=['GET'])
@login_required
def task_generator_bank_structure():
    """Древовидная структура разделов и статистика для Task Studio."""
    _require_manual_task_create_access()
    from collections import defaultdict
    from app.utils.python_bank_import import foundations_metadata
    from app.utils.python_ege_curriculum_import import curriculum_metadata
    from app.utils.python_practice_bank import python_bank_metadata
    thematic = {**foundations_metadata(), **curriculum_metadata(), **python_bank_metadata()}

    task_counts_raw = db.session.query(
        Tasks.course_id, Tasks.task_number, func.count(Tasks.task_id)
    ).filter(Tasks.is_active.is_(True)).group_by(Tasks.course_id, Tasks.task_number).all()
    course_task_counts = {(row[0], row[1]): row[2] for row in task_counts_raw}

    all_templates = CourseTaskTemplate.query.order_by(CourseTaskTemplate.course_id.asc(), CourseTaskTemplate.task_number.asc()).all()
    templates_by_course = defaultdict(list)
    for tpl in all_templates:
        num = tpl.task_number
        cnt = course_task_counts.get((tpl.course_id, num), 0)
        templates_by_course[tpl.course_id].append({
            'id': f'course_{tpl.course_id}_task_{num}',
            'task_number': num,
            'title': f'Задание №{num}',
            'description': tpl.description or f'Тема задания №{num}',
            'task_count': cnt,
        })

    active_courses = Course.query.filter_by(is_active=True).order_by(Course.id.asc()).all()
    courses_data = []
    for c in active_courses:
        cnt = Tasks.query.filter_by(course_id=c.id, is_active=True).count()
        task_tree = list(templates_by_course.get(c.id, []))
        if not task_tree:
            c_task_nums = sorted({k[1] for k in course_task_counts if k[0] == c.id and k[1] is not None and k[1] > 0})
            if c_task_nums:
                task_tree = [{
                    'id': f'course_{c.id}_task_{num}',
                    'task_number': num,
                    'title': f'Задание №{num}',
                    'description': f'Тема задания №{num}',
                    'task_count': course_task_counts.get((c.id, num), 0),
                } for num in c_task_nums]
        courses_data.append({
            'id': c.id,
            'title': c.title,
            'slug': c.slug,
            'task_count': cnt,
            'task_tree': task_tree,
        })

    total_tasks = Tasks.query.filter(Tasks.is_active.is_(True)).count()
    my_tasks = Tasks.query.filter(
        Tasks.is_active.is_(True),
        Tasks.bank_origin == 'manual',
        Tasks.created_by_id == current_user.id
    ).count() if current_user.is_authenticated else 0
    bookmarked = TaskBookmark.query.filter(
        TaskBookmark.user_id == current_user.id
    ).count() if current_user.is_authenticated else 0

    exam_tree = templates_by_course.get(1, [])
    if not exam_tree:
        global_task_number_counts = dict(
            db.session.query(Tasks.task_number, func.count(Tasks.task_id))
            .filter(Tasks.is_active.is_(True), Tasks.bank_category == 'exam')
            .group_by(Tasks.task_number)
            .all()
        )
        for num in range(1, 28):
            exam_tree.append({
                'id': f'exam_{num}',
                'task_number': num,
                'title': f'Задание №{num}',
                'description': f'Тема задания №{num}',
                'task_count': global_task_number_counts.get(num, 0),
            })

    python_modules_map = {}
    for key, meta in thematic.items():
        mod = meta.get('module')
        if not mod:
            continue
        if mod not in python_modules_map:
            python_modules_map[mod] = []
        python_modules_map[mod].append(key)

    python_tree = []
    for mod_name, keys in python_modules_map.items():
        cnt = Tasks.query.filter(Tasks.is_active.is_(True), Tasks.source_prototype.in_(keys)).count()
        python_tree.append({
            'id': f'python_{mod_name}',
            'module': mod_name,
            'title': mod_name,
            'task_count': cnt,
        })

    return jsonify({
        'success': True,
        'stats': {
            'total_tasks': total_tasks,
            'my_tasks': my_tasks,
            'bookmarked_tasks': bookmarked,
        },
        'courses': courses_data,
        'exam_tree': exam_tree,
        'python_tree': python_tree,
    })


@task_generator_bp.route('/task-generator/bank/toggle-bookmark', methods=['POST'])
@login_required
def task_generator_bank_toggle_bookmark():
    """Переключить статус закладки задания для текущего преподавателя."""
    _require_manual_task_create_access()
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    try:
        task_id = int(data.get('task_id'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Некорректный task_id'}), 400

    task = Tasks.query.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': 'Задание не найдено'}), 404

    bm = TaskBookmark.query.filter_by(user_id=current_user.id, task_id=task_id).first()
    if bm:
        db.session.delete(bm)
        db.session.commit()
        is_bookmarked = False
    else:
        new_bm = TaskBookmark(user_id=current_user.id, task_id=task_id)
        db.session.add(new_bm)
        db.session.commit()
        is_bookmarked = True

    total_bookmarks = TaskBookmark.query.filter_by(user_id=current_user.id).count()
    return jsonify({
        'success': True,
        'task_id': task_id,
        'is_bookmarked': is_bookmarked,
        'bookmarked_count': total_bookmarks,
    })


@task_generator_bp.route('/task-generator/bank/save-set', methods=['POST'])
@login_required
def task_generator_bank_save_set():
    """Сохранить подборку выбранных заданий в шаблон (TaskTemplate + TemplateTask)."""
    _require_manual_task_create_access()
    data = request.get_json(silent=True) or request.form.to_dict() or {}
    title = (data.get('title') or '').strip()
    if not title:
        title = f"Подборка от {moscow_now().strftime('%d.%m.%Y %H:%M')}"
    description = (data.get('description') or '').strip() or None
    raw_task_ids = data.get('task_ids') or []
    if isinstance(raw_task_ids, str):
        try:
            raw_task_ids = json.loads(raw_task_ids)
        except Exception:
            raw_task_ids = [x.strip() for x in raw_task_ids.split(',') if x.strip()]

    task_ids = []
    for tid in raw_task_ids:
        try:
            task_ids.append(int(tid))
        except (TypeError, ValueError):
            continue

    if not task_ids:
        return jsonify({'success': False, 'error': 'Выберите хотя бы одно задание для подборки'}), 400

    valid_tasks = Tasks.query.filter(Tasks.task_id.in_(task_ids)).all()
    if not valid_tasks:
        return jsonify({'success': False, 'error': 'Задания не найдены'}), 404

    tpl = TaskTemplate(
        name=title,
        description=description,
        template_type='homework',
        created_by=current_user.id,
    )
    db.session.add(tpl)
    db.session.flush()

    for idx, tid in enumerate(task_ids):
        db.session.add(TemplateTask(
            template_id=tpl.template_id,
            task_id=tid,
            order=idx,
        ))

    db.session.commit()
    return jsonify({
        'success': True,
        'template_id': tpl.template_id,
        'title': tpl.name,
        'tasks_count': len(task_ids),
        'message': f'Подборка «{tpl.name}» успешно сохранена в ваши шаблоны'
    })


@task_generator_bp.route('/task-generator/bank/<int:task_id>/update-solution', methods=['POST'])
@login_required
def task_generator_bank_update_solution(task_id: int):
    """Обновить решение задания."""
    _require_manual_task_create_access()
    task = Tasks.query.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': 'Задание не найдено'}), 404

    data = request.get_json(silent=True) or request.form.to_dict() or {}
    solution_text = (data.get('solution') or data.get('solution_text') or '').strip()

    solution = TaskSolution.query.filter_by(task_id=task.task_id).first()
    if solution:
        solution.solution_text = solution_text
        solution.source = 'manual'
        solution.needs_manual_review = False
    elif solution_text:
        solution = TaskSolution(task_id=task.task_id, solution_text=solution_text, source='manual', needs_manual_review=False)
        db.session.add(solution)

    db.session.commit()
    return jsonify({
        'success': True,
        'task_id': task.task_id,
        'solution': solution_text,
    })


@task_generator_bp.route('/task-generator/stream/start', methods=['POST'])
@login_required
def generator_stream_start():
    """Старт нового 'по одному заданию' потока."""
    _require_task_generator_access()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Некорректный формат запроса'}), 400

    try:
        task_type = int(data.get('task_type'))
    except Exception:
        return jsonify({'success': False, 'error': 'task_type обязателен'}), 400

    lesson_id = data.get('lesson_id')
    template_id = data.get('template_id')
    assignment_type = (data.get('assignment_type') or 'homework').strip()
    use_skipped = bool(data.get('use_skipped', False))

    try:
        exam_course_id = int(data.get('exam_course_id')) if data.get('exam_course_id') else None
    except (TypeError, ValueError):
        exam_course_id = None

    if assignment_type not in ['homework', 'classwork', 'exam']:
        assignment_type = 'homework'

    try:
        lesson_id = int(lesson_id) if lesson_id not in (None, '', False) else None
    except Exception:
        lesson_id = None

    try:
        template_id = int(template_id) if template_id not in (None, '', False) else None
    except Exception:
        template_id = None

    student_id = None
    if lesson_id:
        lesson = Lesson.query.options(db.joinedload(Lesson.student)).get(lesson_id)
        student_id = lesson.student_id if lesson else None

    recipient_ids = None
    raw_rids = data.get('recipient_ids') or data.get('recipientIds')
    if isinstance(raw_rids, list):
        try:
            recipient_ids = [int(x) for x in raw_rids if x is not None]
        except (TypeError, ValueError):
            recipient_ids = None

    official_filter = (data.get('official_filter') or 'all').strip().lower()
    tag = _lesson_tag(lesson_id, assignment_type) if lesson_id else None
    task = get_next_unique_task(task_type, use_skipped=use_skipped, student_id=student_id, lesson_tag=tag, recipient_ids=recipient_ids, course_id=exam_course_id, official_filter=official_filter)

    audit_logger.log(
        action='generator_stream_start',
        entity='Generator',
        entity_id=lesson_id,
        status='success' if task else 'warning',
        metadata={
            'task_type': task_type,
            'assignment_type': assignment_type,
            'lesson_id': lesson_id,
            'template_id': template_id,
            'use_skipped': use_skipped,
            'exam_course_id': exam_course_id,
            'has_task': bool(task),
        }
    )

    if not task:
        return jsonify({'success': True, 'done': True, 'task': None}), 200

    target_user_id = _resolve_target_user_id(lesson_id=lesson_id, recipient_ids=recipient_ids)
    return jsonify({'success': True, 'done': False, 'task': _task_to_payload(task, target_user_id=target_user_id)}), 200


@task_generator_bp.route('/task-generator/stream/next', methods=['GET'])
@task_generator_bp.route('/api/task_generator/tinder_next', methods=['GET'])
@task_generator_bp.route('/sandbox/api/task_generator/tinder_next', methods=['GET'])
@login_required
def api_tinder_next_legacy():
    task_number = request.args.get('task_number', type=int) or 0
    difficulty = request.args.get('difficulty', type=int) or 0
    exam_course_id = request.args.get('exam_course_id', type=int) or 1
    
    if task_number == 0:
        task = Tasks.query.filter_by(course_id=exam_course_id, is_active=True).order_by(func.random()).first()
    else:
        task = Tasks.query.filter_by(task_number=task_number, course_id=exam_course_id, is_active=True).order_by(func.random()).first()
        
    if not task:
        return jsonify({'success': False, 'message': 'Подходящие задачи по выбранным критериям не найдены.'}), 200
        
    return jsonify({
        'success': True,
        'task': _task_to_payload(task)
    }), 200


@task_generator_bp.route('/task-generator/stream/act', methods=['POST'])
@task_generator_bp.route('/api/task_generator/tinder_act', methods=['POST'])
@task_generator_bp.route('/sandbox/api/task_generator/tinder_act', methods=['POST'])
@task_generator_bp.route('/sandbox/api/task_generator/tinder_action', methods=['POST'])
@login_required
def generator_stream_act():
    """Совершить действие над текущим заданием и получить следующее."""
    _require_task_generator_access()
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Некорректный формат запроса'}), 400

    action = (data.get('action') or '').strip()
    if action not in ('accept', 'skip', 'blacklist'):
        return jsonify({'success': False, 'error': 'Неизвестное действие'}), 400

    try:
        task_id = int(data.get('task_id'))
        task_obj = Tasks.query.get(task_id)
        task_type = int(data.get('task_type')) if data.get('task_type') else (task_obj.task_number if task_obj else 1)
    except Exception:
        return jsonify({'success': False, 'error': 'task_id обязателен'}), 400

    lesson_id = data.get('lesson_id')
    template_id = data.get('template_id')
    assignment_type = (data.get('assignment_type') or 'homework').strip()
    use_skipped = bool(data.get('use_skipped', False))

    try:
        stream_exam_course_id = int(data.get('exam_course_id')) if data.get('exam_course_id') else None
    except (TypeError, ValueError):
        stream_exam_course_id = None

    if assignment_type not in ['homework', 'classwork', 'exam']:
        assignment_type = 'homework'

    try:
        lesson_id = int(lesson_id) if lesson_id not in (None, '', False) else None
    except Exception:
        lesson_id = None

    try:
        template_id = int(template_id) if template_id not in (None, '', False) else None
    except Exception:
        template_id = None

    # Для заданий 19–21 тройкой: при действии используем все три task_id
    task_ids_for_action = [task_id]
    try:
        task_obj = Tasks.query.get(task_id)
        if task_obj:
            triplet_ids = _get_triplet_task_ids(task_obj)
            if triplet_ids:
                task_ids_for_action = triplet_ids
    except Exception:
        pass

    message = None
    try:
        if action == 'accept':
            assignment_id_arg = data.get('assignment_id') or data.get('assignmentId')
            try:
                assignment_id_val = int(assignment_id_arg) if assignment_id_arg not in (None, '', False) else None
            except Exception:
                assignment_id_val = None

            if assignment_id_val:
                from core.db_models import AssignmentTask
                max_order = db.session.query(db.func.max(AssignmentTask.order_index)).filter_by(assignment_id=assignment_id_val).scalar() or 0
                for tid in task_ids_for_action:
                    existing = AssignmentTask.query.filter_by(assignment_id=assignment_id_val, task_id=tid).first()
                    if not existing:
                        db.session.add(AssignmentTask(assignment_id=assignment_id_val, task_id=tid, order_index=max_order + 1))
                        max_order += 1
                db.session.commit()
                message = 'Задание добавлено в создаваемую работу.' if len(task_ids_for_action) == 1 else 'Задания добавлены в создаваемую работу.'

            if template_id:
                template = TaskTemplate.query.get(template_id)
                if not template:
                    return jsonify({'success': False, 'error': 'Шаблон не найден'}), 404
                max_order = db.session.query(db.func.max(TemplateTask.order)).filter_by(template_id=template_id).scalar() or 0
                for tid in task_ids_for_action:
                    existing = TemplateTask.query.filter_by(template_id=template_id, task_id=tid).first()
                    if not existing:
                        db.session.add(TemplateTask(template_id=template_id, task_id=tid, order=max_order + 1))
                        max_order += 1
                db.session.commit()

            if lesson_id:
                lesson = Lesson.query.get(lesson_id)
                if not lesson:
                    return jsonify({'success': False, 'error': 'Урок не найден'}), 404
                added_task_ids = []
                for tid in task_ids_for_action:
                    existing = LessonTask.query.filter_by(lesson_id=lesson_id, task_id=tid).first()
                    if not existing:
                        db.session.add(LessonTask(lesson_id=lesson_id, task_id=tid, assignment_type=assignment_type))
                        added_task_ids.append(tid)
                if assignment_type == 'homework':
                    lesson.homework_status = 'assigned_not_done' if lesson.lesson_type != 'introductory' else 'not_assigned'
                    lesson.homework_result_percent = None
                    lesson.homework_result_notes = None

                if added_task_ids and lesson.student:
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
                        task_ids=added_task_ids,
                        link_url=link_url,
                    )

                db.session.commit()
                if added_task_ids:
                    try:
                        from app.lessons.lesson_socket import emit_lesson_tasks_updated
                        emit_lesson_tasks_updated(lesson_id, assignment_type or 'homework')
                    except Exception:
                        pass
                message = f"{'Задание' if len(added_task_ids) == 1 else 'Задания'} добавлено в урок." if added_task_ids else 'Задания уже в уроке.'
            elif not assignment_id_val and not template_id:
                record_usage(task_ids_for_action)
                message = 'Задание принято.' if len(task_ids_for_action) == 1 else 'Тройка заданий 19–21 принята.'

        elif action == 'skip':
            if lesson_id:
                record_skipped(task_ids_for_action, session_tag=_lesson_tag(lesson_id, assignment_type))
                message = 'Задание пропущено для этого урока.' if len(task_ids_for_action) == 1 else 'Тройка 19–21 пропущена для этого урока.'
            else:
                record_skipped(task_ids_for_action, session_tag=None)
                message = 'Задание пропущено.' if len(task_ids_for_action) == 1 else 'Тройка 19–21 пропущена.'

        elif action == 'blacklist':
            reason = (data.get('reason') or 'Добавлено пользователем').strip()[:500]
            record_blacklist(task_ids_for_action, reason=reason)
            message = 'Задание добавлено в чёрный список.' if len(task_ids_for_action) == 1 else 'Тройка 19–21 добавлена в чёрный список.'

    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(
            action='generator_stream_act',
            entity='Task',
            error=str(e),
            metadata={
                'task_id': task_id,
                'task_type': task_type,
                'lesson_id': lesson_id,
                'template_id': template_id,
                'assignment_type': assignment_type,
                'action_taken': action,
            }
        )
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

    audit_logger.log(
        action=f'generator_stream_{action}',
        entity='Task',
        entity_id=task_id,
        status='success',
        metadata={
            'task_type': task_type,
            'lesson_id': lesson_id,
            'template_id': template_id,
            'assignment_type': assignment_type,
            'use_skipped': use_skipped,
        }
    )

    student_id = None
    if lesson_id:
        lesson = Lesson.query.options(db.joinedload(Lesson.student)).get(lesson_id)
        student_id = lesson.student_id if lesson else None

    recipient_ids = None
    raw_rids = data.get('recipient_ids') or data.get('recipientIds')
    if isinstance(raw_rids, list):
        try:
            recipient_ids = [int(x) for x in raw_rids if x is not None]
        except (TypeError, ValueError):
            recipient_ids = None

    tag = _lesson_tag(lesson_id, assignment_type) if lesson_id else None
    official_filter = (data.get('official_filter') or 'all').strip().lower()
    next_task = get_next_unique_task(task_type, use_skipped=use_skipped, student_id=student_id, lesson_tag=tag, recipient_ids=recipient_ids, course_id=stream_exam_course_id, official_filter=official_filter)
    target_user_id = _resolve_target_user_id(lesson_id=lesson_id, recipient_ids=recipient_ids)

    response = {
        'success': True,
        'message': message,
        'done': not bool(next_task),
        'task': _task_to_payload(next_task, target_user_id=target_user_id),
    }
    if action == 'accept' and lesson_id:
        response['return_url'] = url_for(
            'lessons.lesson_interactive_room',
            lesson_id=lesson_id,
            pane='work',
        )
    return jsonify(response), 200


def _normalize_manual_content_html(raw: str) -> str:
    text = (raw or '').strip()
    if not text:
        return '<div class="task-text"></div>'
    # Clean any accidental trailing/stray closing tags (e.g. </p>, </div>, &lt;/p&gt;)
    text = re.sub(r'&lt;/(?:p|div)&gt;', '', text, flags=re.IGNORECASE)
    text = re.sub(r'</(?:p|div)>\s*$', '', text, flags=re.IGNORECASE).strip()
    if not text:
        return '<div class="task-text"></div>'

    # Check if text contains real HTML tags (div, p, pre, code, table, etc.)
    has_html_tags = bool(re.search(r'<(?:div|p|span|pre|code|table|tr|td|th|ul|ol|li|h[1-6]|b|strong|i|em|a|img|br|hr)\b', text, flags=re.IGNORECASE))
    if has_html_tags:
        return prepare_task_content_html(text)
    return normalize_task_plain_text_to_html(text)


def _parse_hints_payload(raw):
    if raw is None:
        return None
    if isinstance(raw, (list, dict)):
        return raw
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None
        try:
            return json.loads(s)
        except Exception:
            return None
    return None


def _parse_difficulty_level(raw):
    if raw is None or raw == '':
        return None
    try:
        d = int(raw)
        if 1 <= d <= 3:
            return d
        if 4 <= d <= 7:
            return 2
        if 8 <= d <= 10:
            return 3
    except (TypeError, ValueError):
        pass
    return None


def _attached_files_list(task: Tasks) -> list:
    return normalize_task_attachments(task.attached_files)


def _attached_files_append(task: Tasks, entry: dict) -> None:
    items = _attached_files_list(task)
    normalized_entry = None
    if isinstance(entry, dict):
        name = (entry.get('name') or entry.get('filename') or '').strip()
        path = (entry.get('path') or '').strip()
        url = (entry.get('url') or entry.get('href') or '').strip()
        if name or path or url:
            normalized_entry = {
                'name': name or ((path or url).split('/')[-1].split('?')[0] or 'file'),
                **({'path': path} if path else {}),
                **({'url': url} if url else {}),
            }
    elif isinstance(entry, str) and entry.strip():
        normalized_entry = {'name': entry.strip().split('/')[-1].split('?')[0] or 'file', 'url': entry.strip()}
    if normalized_entry:
        items.append(normalized_entry)
    task.attached_files = json.dumps(items, ensure_ascii=False)


def _fix_tasks_pk_sequence():
    """Выравнивание sequence Tasks.task_id в PostgreSQL после ручных вставок."""
    try:
        db_url = current_app.config.get('SQLALCHEMY_DATABASE_URI', '') or ''
        is_pg = ('postgresql' in db_url) or ('postgres' in db_url)
        if is_pg:
            db.session.execute(text(
                'SELECT setval(pg_get_serial_sequence(\'"Tasks"\', \'task_id\'), '
                'COALESCE((SELECT MAX("task_id") FROM "Tasks"), 0), true)'
            ))
            db.session.commit()
    except Exception:
        db.session.rollback()


@task_generator_bp.route('/task-generator/upload-image', methods=['POST'])
@login_required
def task_generator_upload_image():
    """Картинка для вставки в условие (возвращает URL под /static/...)."""
    _require_task_generator_access()
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'success': False, 'error': 'Файл не выбран'}), 400
    try:
        from app.uploads.service import save_uploaded_file
        static_root = current_app.static_folder or os.path.join(current_app.root_path, 'static')
        upload_folder = os.path.join(static_root, 'uploads', 'task_bank', str(current_user.id))
        _orig, abs_path, _size = save_uploaded_file(
            file=file,
            base_folder=upload_folder,
            allowed_exts={'png', 'jpg', 'jpeg', 'gif', 'webp', 'svg'},
            max_bytes=15 * 1024 * 1024,
        )
        rel = os.path.relpath(abs_path, static_root).replace('\\', '/')
        url = url_for('static', filename=rel)
        return jsonify({'success': True, 'url': url})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        logger.exception('task_generator_upload_image failed')
        return jsonify({'success': False, 'error': 'Ошибка загрузки'}), 500


@task_generator_bp.route('/task-generator/bank/<int:task_id>/attach', methods=['POST'])
@login_required
def task_generator_bank_attach(task_id: int):
    """Прикрепить файл к уже созданной задаче банка."""
    _require_task_generator_access()
    task = Tasks.query.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': 'Задание не найдено'}), 404
    if (task.bank_origin or '').strip() != 'manual':
        return jsonify({'success': False, 'error': 'Вложения таким способом только для задач, созданных вручную в банке'}), 400
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'success': False, 'error': 'Файл не выбран'}), 400
    try:
        from app.uploads.service import save_uploaded_file
        static_root = current_app.static_folder or os.path.join(current_app.root_path, 'static')
        upload_folder = os.path.join(static_root, 'uploads', 'task_bank', str(current_user.id), str(task_id))
        orig_name, abs_path, _size = save_uploaded_file(
            file=file,
            base_folder=upload_folder,
            allowed_exts={
                'pdf', 'png', 'jpg', 'jpeg', 'gif', 'webp', 'txt', 'doc', 'docx',
                'xls', 'xlsx', 'zip', 'rar', '7z', 'py', 'csv',
            },
            max_bytes=30 * 1024 * 1024,
        )
        rel = os.path.relpath(abs_path, static_root).replace('\\', '/')
        url = url_for('static', filename=rel)
        _attached_files_append(task, {'name': orig_name, 'url': url})
        db.session.commit()
        return jsonify({'success': True, 'name': orig_name, 'url': url})
    except ValueError as e:
        return jsonify({'success': False, 'error': str(e)}), 400
    except Exception as e:
        db.session.rollback()
        logger.exception('task_generator_bank_attach failed')
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@task_generator_bp.route('/task-generator/bank/create', methods=['POST'])
@login_required
def task_generator_bank_create():
    """Создать авторское задание в личном банке из JSON или multipart-формы."""
    _require_manual_task_create_access()
    data = request.get_json(silent=True) if request.is_json else request.form.to_dict()
    data = data or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Ожидается JSON'}), 400

    synthetic_course = synthetic_lesson = None
    synthetic_context_requested = (
        data.get('synthetic_course_id') is not None or data.get('synthetic_lesson_id') is not None
    )
    if synthetic_context_requested:
        try:
            synthetic_course_id = int(data.get('synthetic_course_id'))
            synthetic_lesson_id = int(data.get('synthetic_lesson_id'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Для synthetic-редакции укажите курс и урок'}), 400
        synthetic_course, synthetic_lesson = _resolve_synthetic_task_context(
            synthetic_course_id, synthetic_lesson_id
        )
        if not synthetic_course or not synthetic_lesson:
            return jsonify({
                'success': False,
                'error': 'Указанная synthetic-программа и урок не связаны или safe mode не активен',
            }), 403
        course_id = None
        course = None
    else:
        try:
            course_id = int(data.get('exam_course_id') or data.get('course_id'))
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'exam_course_id обязателен'}), 400

        course = Course.query.filter_by(id=course_id, is_active=True).first()
        if not course:
            return jsonify({'success': False, 'error': 'Программа не найдена или неактивна'}), 404

    raw_task_number = data.get('task_number')
    if raw_task_number in (None, ''):
        task_number = 0
    else:
        try:
            task_number = int(raw_task_number)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Некорректный номер задания (укажите 0 для авторского или номер ЕГЭ/ОГЭ)'}), 400
    if task_number < 0 or task_number > 30:
        return jsonify({'success': False, 'error': 'Номер задания должен быть от 0 (авторское) до 30'}), 400

    valid_numbers = (
        {t.task_number for t in CourseTaskTemplate.query.filter_by(course_id=course_id).all()}
        if course_id is not None else set()
    )
    if task_number != 0 and valid_numbers and task_number not in valid_numbers:
        return jsonify({'success': False, 'error': f'Номер {task_number} не входит в спецификацию выбранной программы'}), 400

    content_html = _normalize_manual_content_html(data.get('content_html') or data.get('content') or '')
    if not re.sub(r'<[^>]+>', '', content_html).strip():
        return jsonify({'success': False, 'error': 'Добавьте условие задания'}), 400
    answer = (data.get('answer') or '').strip() or None
    manual_grading = str(data.get('manual_grading') or data.get('requires_manual_grading') or '').strip().lower() in {'1', 'true', 'yes', 'on'}
    solution_text = (data.get('solution') or '').strip()
    starter_code = (data.get('starter_code') or '').strip() or None
    difficulty_level = _parse_difficulty_level(data.get('difficulty_level'))
    hints = _parse_hints_payload(data.get('hints'))

    raw_answer_spec = data.get('answer_spec')
    answer_spec = None
    if raw_answer_spec:
        if isinstance(raw_answer_spec, str):
            try:
                answer_spec = json.loads(raw_answer_spec)
            except Exception:
                answer_spec = None
        elif isinstance(raw_answer_spec, dict):
            answer_spec = raw_answer_spec

    if answer_spec and isinstance(answer_spec, dict):
        spec_type = answer_spec.get('type')
        if spec_type == 'single_choice' and not answer:
            for opt in answer_spec.get('options', []):
                if opt.get('is_correct') or opt.get('correct'):
                    answer = str(opt.get('value', ''))
                    break
        elif spec_type == 'matching' and not answer:
            pairs_map = {}
            for p in answer_spec.get('pairs', []):
                if p.get('key') and (p.get('correct_value') or p.get('value')):
                    pairs_map[str(p['key'])] = str(p.get('correct_value') or p.get('value'))
            if pairs_map:
                answer = json.dumps(pairs_map, ensure_ascii=False)
        elif spec_type == 'code':
            if not starter_code and answer_spec.get('starter_code'):
                starter_code = answer_spec['starter_code']
        elif spec_type == 'long_answer':
            manual_grading = True

    synthetic_binding = None
    revision_source = None
    if synthetic_course:
        try:
            revision_source_id = int(data.get('revision_of_task_id'))
        except (TypeError, ValueError):
            return jsonify({
                'success': False,
                'error': 'Synthetic-задание можно создать только как новую редакцию упражнения с привязкой к навыку',
            }), 400
        revision_source = Tasks.query.get(revision_source_id)
        if (not revision_source
                or revision_source.created_by_id != current_user.id
                or revision_source.bank_category != 'synthetic_adaptive_draft'
                or not str(revision_source.source_key or '').startswith('boostudy.synthetic.adaptive-v1/')):
            return jsonify({'success': False, 'error': 'Исходное synthetic-упражнение недоступно для редакции'}), 403
        old_spec = revision_source.answer_spec if isinstance(revision_source.answer_spec, dict) else {}
        old_binding = old_spec.get('synthetic_course_skill_binding')
        if not isinstance(old_binding, dict):
            return jsonify({'success': False, 'error': 'У исходного упражнения нет привязки к навыку'}), 409
        try:
            same_context = (
                old_binding.get('contract') == 'boostudy.synthetic-course-skill.v1'
                and int(old_binding.get('course_id')) == int(synthetic_course.course_id)
                and int(old_binding.get('lesson_id')) == int(synthetic_lesson.lesson_id)
                and int(old_binding.get('course_version')) == int(synthetic_course.current_version or 1)
            )
        except (TypeError, ValueError):
            same_context = False
        if not same_context:
            return jsonify({
                'success': False,
                'error': 'Версия курса или урока изменилась; заново проверьте привязку упражнения',
            }), 409
        if not isinstance(answer_spec, dict):
            answer_spec = {}
        synthetic_binding = dict(old_binding)
        answer_spec['synthetic_course_skill_binding'] = synthetic_binding
        if answer and answer_appears_in_labeled_example(content_html, answer):
            return jsonify({
                'success': False,
                'error': 'Пример формата содержит эталонный ответ. Укажите нейтральный пример или опишите формат словами.',
            }), 400

    site_task_id = f'manual:{uuid.uuid4()}'

    _fix_tasks_pk_sequence()

    try:
        task = Tasks(
            course_id=course_id,
            task_number=task_number,
            site_task_id=site_task_id,
            source_url=None,
            content_html=content_html,
            answer=answer,
            answer_spec=answer_spec,
            attached_files=None,
            created_by_id=current_user.id,
            bank_origin='manual',
            starter_code=starter_code,
            difficulty_level=difficulty_level,
            max_score=max(1, min(100, int(data.get('max_score') or 1))),
            hints=hints,
        )
        if synthetic_course:
            task.bank_category = 'synthetic_adaptive_draft'
            task.source_key = (
                f'boostudy.synthetic.adaptive-v1/{synthetic_course.course_id}/'
                f'{synthetic_lesson.lesson_id}/revision/{revision_source.task_id}/{uuid.uuid4().hex}'
            )
        db.session.add(task)
        db.session.flush()
        if synthetic_binding is not None:
            from app.ai_lab.platform_homework import _task_fingerprint
            from sqlalchemy.orm.attributes import flag_modified

            synthetic_binding['task_fingerprint'] = _task_fingerprint(task)
            persisted_spec = dict(task.answer_spec or {})
            persisted_spec['synthetic_course_skill_binding'] = synthetic_binding
            task.answer_spec = persisted_spec
            flag_modified(task, 'answer_spec')

        uploaded_files = request.files.getlist('files') + request.files.getlist('files[]')
        if uploaded_files:
            from app.uploads.service import save_uploaded_file
            static_root = current_app.static_folder or os.path.join(current_app.root_path, 'static')
            upload_folder = os.path.join(static_root, 'uploads', 'task_bank', str(current_user.id), str(task.task_id))
            allowed_exts = {
                'pdf', 'png', 'jpg', 'jpeg', 'gif', 'webp', 'txt', 'doc', 'docx',
                'xls', 'xlsx', 'zip', 'rar', '7z', 'py', 'csv',
            }
            for file in uploaded_files:
                if not file or not file.filename:
                    continue
                orig_name, abs_path, _size = save_uploaded_file(
                    file=file, base_folder=upload_folder, allowed_exts=allowed_exts,
                    max_bytes=30 * 1024 * 1024,
                )
                rel = os.path.relpath(abs_path, static_root).replace('\\', '/')
                _attached_files_append(task, {'name': orig_name, 'url': url_for('static', filename=rel)})

        if solution_text:
            sol = TaskSolution.query.filter_by(task_id=task.task_id).first()
            if sol:
                sol.solution_text = solution_text
                sol.source = 'manual'
                sol.needs_manual_review = False
            else:
                db.session.add(TaskSolution(
                    task_id=task.task_id,
                    solution_text=solution_text,
                    source='manual',
                    needs_manual_review=False,
                ))

        try:
            from app.realtime.events import emit_task_bank_event
            db.session.flush()
            emit_task_bank_event(
                'task_bank.task_created',
                task_id=task.task_id,
                task_number=task.task_number,
                title=getattr(task, 'site_task_id', '') or f"№{task.task_number}",
                actor_id=getattr(current_user, 'id', None),
            )
        except Exception:
            pass
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception('task_generator_bank_create failed')
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

    audit_logger.log(
        action='bank_create_manual_task',
        entity='Task',
        entity_id=task.task_id,
        status='success',
        metadata={
            'course_id': course_id,
            'synthetic_course_id': synthetic_course.course_id if synthetic_course else None,
            'synthetic_lesson_id': synthetic_lesson.lesson_id if synthetic_lesson else None,
            'revision_of_task_id': revision_source.task_id if revision_source else None,
            'task_number': task_number,
            'site_task_id': site_task_id,
            'owner_id': current_user.id,
        },
    )

    task_payload = _task_to_payload(task)
    task_payload['max_score'] = task.max_score or 1
    task_payload['requires_manual_grading'] = manual_grading or not bool(answer)
    return jsonify({
        'success': True,
        'task_id': task.task_id,
        'task': task_payload,
    }), 201


@task_generator_bp.route('/task-generator/bank/import-json', methods=['POST'])
@login_required
def task_generator_bank_import_json():
    """Импорт заданий в личный банк из JSON от ИИ-агента."""
    _require_manual_task_create_access()
    from app.assignments.ai_importer import parse_and_convert_ai_homework

    course_id = None
    raw_payload = None

    if request.is_json:
        data = request.get_json(silent=True) or {}
        course_id = data.get('course_id') or data.get('exam_course_id')
        raw_payload = data.get('json_data') if 'json_data' in data else data
    else:
        file = request.files.get('file')
        if file and file.filename:
            try:
                raw_payload = file.read().decode('utf-8')
            except Exception as e:
                return jsonify({'success': False, 'message': f'Не удалось прочитать файл: {e}'}), 400
        else:
            raw_payload = request.form.get('json_data') or request.form.get('content')
        course_id = request.form.get('course_id') or request.form.get('exam_course_id')

    if not raw_payload:
        return jsonify({'success': False, 'message': 'Загрузите .json файл или вставьте текст JSON'}), 400

    try:
        parsed_course_id = int(course_id) if course_id else None
    except (ValueError, TypeError):
        parsed_course_id = None

    try:
        result = parse_and_convert_ai_homework(
            raw_payload,
            user_id=current_user.id,
            course_id=parsed_course_id,
        )
        return jsonify(result)
    except ValueError as val_err:
        return jsonify({'success': False, 'message': str(val_err)}), 400
    except Exception as exc:
        db.session.rollback()
        logger.exception('Failed to import bank tasks from AI JSON')
        return jsonify({'success': False, 'message': f'Ошибка при импорте: {exc}'}), 500


@task_generator_bp.route('/task-generator/bank/<int:task_id>/save', methods=['POST'])
@login_required
def task_generator_bank_save(task_id: int):
    """Обновить личное авторское задание из банка."""
    _require_task_generator_access()
    task = Tasks.query.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': 'Задание не найдено'}), 404

    task_answer_spec = task.answer_spec if isinstance(task.answer_spec, dict) else {}
    if isinstance(task_answer_spec.get('synthetic_course_skill_binding'), dict):
        return jsonify({
            'success': False,
            'error': 'Привязанное synthetic-задание неизменяемо. Создайте новую редакцию в контексте его курса и урока.',
        }), 409

    is_admin = bool(getattr(current_user, 'is_admin', lambda: False)())
    is_python_bank_task = getattr(task, 'bank_category', 'exam') == 'python_practice'
    if is_python_bank_task:
        _require_manual_task_create_access()
    elif task.bank_origin != 'manual' or (task.created_by_id != current_user.id and not is_admin):
        return jsonify({'success': False, 'error': 'Можно редактировать только свои авторские задания'}), 403

    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify({'success': False, 'error': 'Ожидается JSON'}), 400
    if is_python_bank_task and set(data) - {'difficulty_level'}:
        return jsonify({'success': False, 'error': 'В авторском банке Python здесь можно изменить только сложность'}), 400

    editable = {'content', 'answer', 'solution', 'starter_code', 'max_score', 'difficulty_level', 'hints', 'answer_spec', 'task_number'}
    if not editable.intersection(data):
        return jsonify({'success': False, 'error': 'Передайте хотя бы одно поле задания'}), 400

    try:
        if 'task_number' in data:
            try:
                tn = int(data.get('task_number'))
                if tn > 0:
                    task.task_number = tn
            except (TypeError, ValueError):
                pass
        if 'answer' in data:
            raw_ans = data.get('answer')
            if raw_ans is None:
                task.answer = None
            else:
                task.answer = str(raw_ans).strip() or None
        if 'content' in data:
            content_html = _normalize_manual_content_html(data.get('content') or '')
            if not re.sub(r'<[^>]+>', '', content_html).strip():
                return jsonify({'success': False, 'error': 'Добавьте условие задания'}), 400
            task.content_html = content_html
        if 'starter_code' in data:
            task.starter_code = str(data.get('starter_code') or '').strip() or None
        if 'max_score' in data:
            task.max_score = max(1, min(100, int(data.get('max_score') or 1)))
        if 'answer_spec' in data:
            raw_spec = data.get('answer_spec')
            if raw_spec is None or raw_spec == '':
                task.answer_spec = None
            elif isinstance(raw_spec, str):
                try:
                    task.answer_spec = json.loads(raw_spec)
                except Exception:
                    task.answer_spec = None
            elif isinstance(raw_spec, dict):
                task.answer_spec = raw_spec
        if 'hints' in data:
            task.hints = _parse_hints_payload(data.get('hints'))
        if 'solution' in data:
            solution_text = str(data.get('solution') or '').strip()
            solution = TaskSolution.query.filter_by(task_id=task.task_id).first()
            if solution:
                solution.solution_text = solution_text
                solution.source = 'manual'
            elif solution_text:
                db.session.add(TaskSolution(task_id=task.task_id, solution_text=solution_text, source='manual'))

        if 'difficulty_level' in data:
            raw_d = data.get('difficulty_level')
            if raw_d is None or raw_d == '':
                task.difficulty_level = None
            else:
                d = _parse_difficulty_level(raw_d)
                if d is None:
                    return jsonify({'success': False, 'error': 'Сложность: целое 1–3 (лёгкая/средняя/сложная) или пусто'}), 400
                task.difficulty_level = d

        try:
            from app.realtime.events import emit_task_bank_event
            emit_task_bank_event(
                'task_bank.task_updated',
                task_id=task.task_id,
                task_number=task.task_number,
                title=getattr(task, 'site_task_id', '') or f"№{task.task_number}",
                actor_id=getattr(current_user, 'id', None),
            )
        except Exception:
            pass
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception('task_generator_bank_save failed')
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

    audit_logger.log(
        action='bank_update_task',
        entity='Task',
        entity_id=task.task_id,
        status='success',
        metadata={'updated': sorted(editable.intersection(data))},
    )
    task_payload = _task_to_payload(task)
    if task_payload:
        task_payload['can_edit'] = True
    return jsonify({
        'success': True,
        'task_id': task.task_id,
        'task': task_payload,
        'answer': task.answer,
        'difficulty_level': task.difficulty_level,
    })


@task_generator_bp.route('/task-generator/bank/<int:task_id>/delete', methods=['POST'])
@login_required
def task_generator_bank_delete(task_id: int):
    """Полное удаление задания из таблицы Tasks (с очисткой зависимостей)."""
    _require_task_generator_access()
    data = request.get_json(silent=True) or {}
    try:
        confirm = int(data.get('confirm_task_id'))
    except (TypeError, ValueError):
        confirm = None
    if confirm != task_id:
        return jsonify({
            'success': False,
            'error': 'Подтвердите удаление: в теле запроса укажите confirm_task_id, совпадающий с ID в URL.',
        }), 400

    task = Tasks.query.get(task_id)
    if not task:
        return jsonify({'success': False, 'error': 'Задание не найдено'}), 404

    try:
        t_num = getattr(task, 'task_number', None)
        _purge_task_dependencies(task_id)
        db.session.delete(task)
        try:
            from app.realtime.events import emit_task_bank_event
            emit_task_bank_event(
                'task_bank.task_deleted',
                task_id=task_id,
                task_number=t_num,
                actor_id=getattr(current_user, 'id', None),
            )
        except Exception:
            pass
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        logger.exception('task_generator_bank_delete failed')
        return jsonify({
            'success': False,
            'error': str(e) or 'Не удалось удалить задание (возможны связи в БД).',
        }), 500

    audit_logger.log(
        action='bank_delete_task',
        entity='Task',
        entity_id=task_id,
        status='success',
        metadata={},
    )
    return jsonify({'success': True, 'task_id': task_id})


@task_generator_bp.route('/task-generator/bank', methods=['GET'])
@login_required
def task_generator_bank():
    """Каноничная V2-страница банка заданий."""
    _require_manual_task_create_access()

    return_to = (request.args.get('return_to') or '').strip()
    # Возвращаем только на внутренний путь: так ссылка «в конструктор» не может
    # стать внешним редиректом из query string.
    if not return_to.startswith('/') or return_to.startswith('//'):
        return_to = url_for('task_generator.task_generator')

    platform_code_creation_enabled = False
    try:
        from app.ai_lab.platform_homework import platform_homework_enabled
        platform_code_creation_enabled = bool(platform_homework_enabled(int(current_user.id)))
    except Exception:
        platform_code_creation_enabled = False
    from app.assignments.routes import get_user_scope, get_students_for_tutor
    from app.models import SchoolGroup, GroupStudent

    scope = get_user_scope(current_user)
    if scope.get('can_see_all'):
        recipient_options = (
            Student.query.filter(Student.is_active.is_(True))
            .order_by(Student.name.asc(), Student.student_id.asc())
            .limit(500)
            .all()
        )
    else:
        tutor_students = get_students_for_tutor(current_user.id) or []
        ids = [int(s.student_id) for s in tutor_students if getattr(s, 'student_id', None)]
        recipient_options = (
            Student.query.filter(Student.student_id.in_(ids))
            .order_by(Student.name.asc(), Student.student_id.asc())
            .limit(500)
            .all()
        ) if ids else []

    if scope.get('can_see_all'):
        available_groups = SchoolGroup.query.filter_by(status='active').order_by(SchoolGroup.title.asc()).all()
    else:
        available_groups = SchoolGroup.query.filter_by(
            status='active', owner_user_id=current_user.id
        ).order_by(SchoolGroup.title.asc()).all()

    group_members_map = {}
    try:
        for _g in available_groups or []:
            _gid = getattr(_g, 'group_id', None)
            if _gid is None:
                continue
            rows = GroupStudent.query.filter_by(group_id=int(_gid)).all()
            group_members_map[str(_gid)] = [int(r.student_id) for r in rows if getattr(r, 'student_id', None)]
    except Exception:
        group_members_map = {}

    students_data = [
        {
            'student_id': s.student_id,
            'name': s.name or f"Ученик #{s.student_id}",
            'tg_username': getattr(s, 'tg_username', '') or '',
            'school_class': getattr(s, 'school_class', '') or '',
        }
        for s in recipient_options
    ]
    groups_data = [
        {
            'group_id': g.group_id,
            'title': g.title,
            'student_ids': group_members_map.get(str(g.group_id), []),
        }
        for g in (available_groups or [])
    ]

    initial_mode = (request.args.get('mode') or 'explore').strip().lower()
    if initial_mode not in ('explore', 'assignment'):
        initial_mode = 'explore'

    initial_assignment_tasks = []
    target_assignment_id = request.args.get('assignment_id', type=int)
    if target_assignment_id and initial_mode == 'assignment':
        target_assignment = Assignment.query.get(target_assignment_id)
        if target_assignment and (scope.get('can_see_all') or target_assignment.created_by_id == current_user.id):
            initial_assignment_tasks = [
                {
                    'task_id': int(assignment_task.task_id),
                    'task_number': assignment_task.task.task_number,
                    'topic': ', '.join(topic.name for topic in (assignment_task.task.topics or []) if topic.name),
                    'content_html': prepare_task_content_html(assignment_task.task.content_html or ''),
                    'is_official': bool(getattr(assignment_task.task, 'is_official', True)),
                    'official_note': getattr(assignment_task.task, 'official_note', None),
                    'answer': assignment_task.answer_override or assignment_task.task.answer or '',
                    'answer_spec': assignment_task.task.answer_spec or {},
                    'starter_code': assignment_task.task.starter_code or '',
                    'max_score': assignment_task.max_score or 1,
                    'source': 'Уже в работе',
                }
                for assignment_task in sorted(
                    target_assignment.tasks or [],
                    key=lambda item: (item.order_index if item.order_index is not None else 0, item.task_id),
                )
                if assignment_task.task
            ]

    initial_recipient_ids = []
    recipients_param = request.args.get('recipient_ids') or ''
    if recipients_param:
        try:
            initial_recipient_ids = [int(x.strip()) for x in recipients_param.split(',') if x.strip().isdigit()]
        except Exception:
            initial_recipient_ids = []

    return render_template(
        'sandbox/task_bank.html',
        return_to=return_to,
        platform_code_creation_enabled=platform_code_creation_enabled,
        students_data=students_data,
        groups_data=groups_data,
        initial_mode=initial_mode,
        initial_recipient_ids=initial_recipient_ids,
        initial_assignment_tasks=initial_assignment_tasks,
    )


@task_generator_bp.route('/task-generator/bank/<int:task_id>', methods=['GET'])
@login_required
def task_generator_bank_detail(task_id: int):
    """Полноразмерный V2-просмотр одного задания из банка."""
    _require_manual_task_create_access()
    task = Tasks.query.filter_by(task_id=task_id).first_or_404()
    if task.ingest_status == 'retired_2027' or (not task.is_active and task.bank_origin != 'scraped'):
        abort(404)

    return_to = (request.args.get('return_to') or '').strip()
    if not return_to.startswith('/') or return_to.startswith('//'):
        return_to = url_for('task_generator.task_generator')
    back_to = (request.args.get('back_to') or '').strip()
    if not back_to.startswith('/task-generator/bank') or back_to.startswith('//'):
        back_to = url_for('task_generator.task_generator_bank', return_to=return_to)

    return render_template(
        'sandbox/task_bank_detail.html',
        task_id=task.task_id,
        bank_category=getattr(task, 'bank_category', 'exam'),
        return_to=return_to,
        back_to=back_to,
    )


@task_generator_bp.route('/results')
@login_required
def generate_results():
    """Legacy URL (generator era). Kept as alias to /assignments/generator/results."""
    return redirect(url_for('assignments.assignments_generator_results', **request.args))

@task_generator_bp.route('/action', methods=['POST'])
@login_required
def task_action():
    """Действия с заданиями (принять, пропустить, в черный список)"""
    _require_task_generator_access()
    try:
        data = request.get_json(silent=True) or {}  # Безопасно парсим JSON (не падаем на пустом/битом теле)
        if not isinstance(data, dict):  # Проверяем, что пришёл объект
            return jsonify({'success': False, 'error': 'Некорректный формат запроса'}), 400  # Возвращаем 400 вместо 500
        logger.info(f"📥 Получен запрос task_action: {data}")
        
        action = data.get('action')
        task_ids = data.get('task_ids', [])  # Сырые ID заданий (могут прийти строками)
        lesson_id = data.get('lesson_id')  # Сырой ID урока (может прийти строкой)
        template_id = data.get('template_id')  # Получаем template_id из запроса

        if lesson_id is not None and lesson_id != '':  # Если lesson_id вообще передали
            try:
                lesson_id = int(lesson_id)  # Приводим к int
            except (ValueError, TypeError):
                logger.warning(f"⚠️ Некорректный lesson_id: {lesson_id}, тип: {type(lesson_id)}")  # Логируем проблему
                lesson_id = None  # Сбрасываем lesson_id, чтобы ветки работали корректно
        else:
            lesson_id = None  # Явно нормализуем пустые значения в None

        normalized_task_ids = []  # Сюда соберём только валидные int
        for raw_id in (task_ids or []):  # Проходим по входному списку (или пустому)
            try:
                normalized_task_ids.append(int(raw_id))  # Приводим к int (поддерживает строки "123")
            except (ValueError, TypeError):
                logger.warning(f"⚠️ Пропускаем некорректный task_id: {raw_id}, тип: {type(raw_id)}")  # Логируем мусор
        task_ids = normalized_task_ids  # Подменяем список на нормализованный
        
        if template_id is not None:
            try:
                template_id = int(template_id)
            except (ValueError, TypeError):
                logger.warning(f"⚠️ Некорректный template_id: {template_id}, тип: {type(template_id)}")
                template_id = None
        
        logger.info(f"📋 Параметры запроса: action={action}, task_ids={task_ids}, lesson_id={lesson_id}, template_id={template_id} (тип: {type(template_id)})")

        if not action or not task_ids:
            logger.error(f"❌ Неверные параметры: action={action}, task_ids={task_ids}")
            return jsonify({'success': False, 'error': 'Неверные параметры'}), 400

        assignment_type = data.get('assignment_type', 'homework')
        assignment_type = assignment_type if assignment_type in ['homework', 'classwork', 'exam'] else 'homework'
        logger.info(f"📝 Тип задания: {assignment_type}")

        if action == 'accept':
            if template_id:
                logger.info(f"🎯 Принятие заданий с template_id={template_id}, task_ids={task_ids}")
                try:
                    from app.models import TaskTemplate, TemplateTask
                    
                    template = TaskTemplate.query.get(template_id)
                    if not template:
                        logger.error(f"❌ Шаблон {template_id} не найден")
                        return jsonify({'success': False, 'error': 'Шаблон не найден'}), 404
                    
                    logger.info(f"✅ Шаблон найден: {template.name} (ID: {template_id})")
                    
                    max_order = db.session.query(db.func.max(TemplateTask.order)).filter_by(template_id=template_id).scalar() or 0
                    logger.info(f"📊 Текущий максимальный порядок в шаблоне: {max_order}")
                    
                    added_to_template = 0
                    skipped_tasks = []
                    for task_id in task_ids:
                        existing = TemplateTask.query.filter_by(template_id=template_id, task_id=task_id).first()
                        if not existing:
                            max_order += 1
                            template_task = TemplateTask(
                                template_id=template_id,
                                task_id=task_id,
                                order=max_order
                            )
                            db.session.add(template_task)
                            added_to_template += 1
                            logger.info(f"➕ Добавлено задание {task_id} в шаблон {template_id} с порядком {max_order}")
                        else:
                            skipped_tasks.append(task_id)
                            logger.info(f"⏭️ Задание {task_id} уже есть в шаблоне {template_id}, пропускаем")
                    
                    if added_to_template > 0:
                        db.session.commit()
                        logger.info(f"✅ Успешно добавлено {added_to_template} заданий в шаблон {template_id}")
                        
                        saved_count = TemplateTask.query.filter_by(template_id=template_id).count()
                        logger.info(f"🔍 Проверка: в шаблоне {template_id} теперь {saved_count} заданий")
                        
                        if skipped_tasks:
                            logger.info(f"⏭️ Пропущено заданий (уже были в шаблоне): {skipped_tasks}")
                    else:
                        logger.info(f"ℹ️ Все задания уже были в шаблоне {template_id}")
                except Exception as e:
                    db.session.rollback()
                    logger.error(f"❌ Ошибка при добавлении заданий в шаблон {template_id}: {e}", exc_info=True)
                    return jsonify({'success': False, 'error': 'Ошибка при добавлении заданий в шаблон'}), 500
            else:
                logger.info(f"ℹ️ Принятие заданий без template_id, task_ids={task_ids}")
            
            if lesson_id:
                lesson = Lesson.query.get(lesson_id)
                if not lesson:
                    return jsonify({'success': False, 'error': 'Урок не найден'}), 404

                added_count = 0
                added_task_ids = []
                for task_id in task_ids:
                    existing = LessonTask.query.filter_by(lesson_id=lesson_id, task_id=task_id).first()
                    if not existing:
                        lesson_task = LessonTask(lesson_id=lesson_id, task_id=task_id, assignment_type=assignment_type)
                        db.session.add(lesson_task)
                        added_count += 1
                        added_task_ids.append(task_id)
                if assignment_type == 'homework':
                    lesson.homework_status = 'assigned_not_done' if lesson.lesson_type != 'introductory' else 'not_assigned'
                    lesson.homework_result_percent = None
                    lesson.homework_result_notes = None
                if added_count > 0 and lesson.student:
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
                        task_ids=added_task_ids,
                        link_url=link_url,
                    )

                try:
                    db.session.commit()
                    try:
                        from app.lessons.lesson_socket import emit_lesson_tasks_updated
                        emit_lesson_tasks_updated(lesson_id, assignment_type or 'homework')
                    except Exception:
                        pass
                    audit_logger.log(
                        action='accept_tasks',
                        entity='Lesson',
                        entity_id=lesson_id,
                        status='success',
                        metadata={
                            'task_ids': task_ids,
                            'task_count': len(task_ids),
                            'assignment_type': assignment_type,
                            'student_id': lesson.student_id,
                            'student_name': lesson.student.name if lesson.student else None
                        }
                    )
                except Exception as e:
                    db.session.rollback()
                    audit_logger.log_error(
                        action='accept_tasks',
                        entity='Lesson',
                        entity_id=lesson_id,
                        error=str(e)
                    )
                    return jsonify({'success': False, 'error': 'Ошибка при сохранении'}), 500

                if template_id:
                    message = f'{len(task_ids)} заданий добавлено в домашнее задание и в шаблон.'
                elif assignment_type == 'classwork':
                    message = f'{len(task_ids)} заданий добавлено в классную работу.'
                else:
                    message = f'{len(task_ids)} заданий добавлено в домашнее задание.'
            else:
                try:
                    record_usage(task_ids)
                    
                    audit_logger.log(
                        action='accept_tasks',
                        entity='Task',
                        entity_id=None,
                        status='success',
                        metadata={
                            'task_ids': task_ids,
                            'task_count': len(task_ids)
                        }
                    )
                except Exception as e:
                    audit_logger.log_error(
                        action='accept_tasks',
                        entity='Task',
                        error=str(e)
                    )
                    return jsonify({'success': False, 'error': 'Ошибка при записи'}), 500
                message = f'{len(task_ids)} заданий принято.'
        elif action == 'skip':
            if lesson_id:
                lesson = Lesson.query.options(db.joinedload(Lesson.student)).get(lesson_id)
                audit_logger.log(
                    action='skip_tasks',
                    entity='Lesson',
                    entity_id=lesson_id,
                    status='success',
                    metadata={
                        'task_ids': task_ids,
                        'task_count': len(task_ids),
                        'assignment_type': assignment_type,
                        'student_id': lesson.student_id if lesson else None
                    }
                )
                if assignment_type == 'classwork':
                    message = f'{len(task_ids)} заданий пропущено в режиме классной работы.'
                else:
                    message = f'{len(task_ids)} заданий пропущено (только для этого урока).'
            else:
                record_skipped(task_ids)
                audit_logger.log(
                    action='skip_tasks',
                    entity='Task',
                    entity_id=None,
                    status='success',
                    metadata={
                        'task_ids': task_ids,
                        'task_count': len(task_ids)
                    }
                )
                message = f'{len(task_ids)} заданий пропущено.'
        elif action == 'blacklist':
            reason = data.get('reason', 'Добавлено пользователем')
            record_blacklist(task_ids, reason=reason)
            audit_logger.log(
                action='blacklist_tasks',
                entity='Task',
                entity_id=None,
                status='success',
                metadata={
                    'task_ids': task_ids,
                    'task_count': len(task_ids),
                    'reason': reason
                }
            )
            message = f'{len(task_ids)} заданий добавлено в черный список.'
        else:
            return jsonify({'success': False, 'error': 'Неизвестное действие'}), 400

        response_data = {'success': True, 'message': message}
        if template_id:
            response_data['template_id'] = template_id
            try:
                template = TaskTemplate.query.get(template_id)
                if template:
                    response_data['template_name'] = template.name
            except Exception as e:
                logger.warning(f"Не удалось получить информацию о шаблоне {template_id}: {e}")
        
        return jsonify(response_data)

    except Exception as e:
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@task_generator_bp.route('/accepted')
@login_required
def show_accepted():
    """
    Legacy URL (generator era). Kept as alias.
    Новая точка входа: /assignments/accepted
    """
    task_type = request.args.get('task_type', type=int, default=None)
    assignment_type = (request.args.get('assignment_type') or 'homework').strip().lower()
    create = (request.args.get('create') or '').strip()
    return redirect(url_for('assignments.assignments_accepted', task_type=task_type, assignment_type=assignment_type, create=create))

@task_generator_bp.route('/accepted/clear', methods=['POST'])
@login_required
def clear_accepted():
    """Очистить принятые задания (UsageHistory)."""
    _require_task_generator_access()

    raw = (request.form.get('task_type') or '').strip()
    assignment_type = (request.form.get('assignment_type') or 'homework').strip().lower()
    task_type = None
    if raw:
        try:
            task_type = int(raw)
        except Exception:
            task_type = None

    deleted_count = None
    try:
        q = UsageHistory.query
        if task_type:
            q = q.join(Tasks, Tasks.task_id == UsageHistory.task_fk).filter(Tasks.task_number == task_type)
        deleted_count = q.count()
    except Exception:
        deleted_count = None

    try:
        reset_history(task_type=task_type)
    except Exception as e:
        try:
            db.session.rollback()
        except Exception:
            pass
        flash(f'Не удалось очистить принятые задания: {e}', 'danger')
        return redirect(url_for('assignments.assignments_accepted', assignment_type=assignment_type, task_type=task_type))

    try:
        audit_logger.log(
            action='accepted_clear',
            entity='Task',
            entity_id=None,
            status='success',
            metadata={'task_type': task_type, 'deleted_count': deleted_count},
        )
    except Exception:
        pass

    if task_type:
        flash('Принятые задания этого типа очищены.', 'success')
    else:
        flash('Все принятые задания очищены.', 'success')

    return redirect(url_for('assignments.assignments_accepted', assignment_type=assignment_type, task_type=task_type))

@task_generator_bp.route('/skipped')
@login_required
def show_skipped():
    """Legacy URL (generator era). Kept as alias to /assignments/skipped."""
    task_type = request.args.get('task_type', type=int, default=None)
    return redirect(url_for('assignments.assignments_skipped', task_type=task_type))
