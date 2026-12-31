"""
API маршруты
"""
import json
import logging
import os
import secrets
from flask import Blueprint, jsonify, request, flash, redirect, url_for, render_template, current_app, session
from flask_login import login_required, current_user
import random
import string
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, or_
from app.api import api_bp
from app import csrf
from app.limiter import limiter
from app.models import (
    db,
    Student,
    Lesson,
    Tasks,
    User,
    Enrollment,
    UserProfile,
    Course,
    Assignment,
    TheoryBlock,
    TheoryGroup,
    StudentTheoryState,
    LibraryMaterial,
    StudentWorkspaceFile,
)
from app.notifications.service import notify_student_and_parents
from app.students.forms import normalize_school_class
from app.utils.student_id_manager import assign_platform_id_if_needed
from app.auth.rbac_utils import get_user_scope, has_permission
from app.utils.support_core import (
    SUPPORT_STATUS_TRANSITIONS, SUPPORT_STATUSES,
    normalize_support_category, normalize_support_reason, sanitize_support_url_context,
)
from flask_login import current_user
from core.audit_logger import audit_logger
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


def _absolute_app_url(path: str) -> str:
    base = (os.environ.get('APP_URL') or '').rstrip('/')
    if base:
        return f'{base}{path}'
    return path


@api_bp.route('/api/python-programming/final-test', methods=['GET'])
@login_required
def api_python_programming_final_test():
    """Выдать ученику случайный итоговый вариант по программированию."""
    from app.utils.python_programming_bank import (
        build_programming_final_test,
        load_programming_bank,
        validate_programming_bank,
    )

    course_id = request.args.get('course_id', type=int)
    if not course_id:
        return jsonify({'success': False, 'error': 'Не указан курс теории'}), 400
    student = Student.query.filter_by(user_id=current_user.id).first() if current_user.is_student() else None
    course = Course.query.get(course_id)
    if course and any(m in (course.title or '').casefold() for m in ('программ', 'python')):
        blocks = TheoryBlock.query.filter(TheoryBlock.course_id == course_id).all()
    else:
        blocks = (
            TheoryBlock.query
            .join(TheoryGroup, TheoryGroup.id == TheoryBlock.group_id)
            .filter(
                TheoryBlock.course_id == course_id,
                or_(
                    TheoryGroup.name.ilike('%программ%'),
                    TheoryGroup.name.ilike('%python%'),
                ),
            )
            .all()
        )
    states = {
        row.task_number
        for row in StudentTheoryState.query.filter_by(student_id=student.student_id, course_id=course_id).all()
        if row.is_read or int(row.reading_progress or 0) >= 100
    } if student else set()
    progress = round(len(states) * 100 / len(blocks)) if blocks else 0
    if student and progress < 100:
        return jsonify({
            'success': False,
            'locked': True,
            'progress': progress,
            'error': f'Сначала изучи всю теорию: сейчас пройдено {progress}%.',
        }), 403

    seed_value = request.args.get('seed')
    if seed_value is not None:
        try:
            seed = int(seed_value)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'seed должен быть целым числом'}), 400
    else:
        seed = None

    try:
        bank = load_programming_bank()
        report = validate_programming_bank(bank)
        user_id = current_user.id if current_user.is_authenticated else None
        session_key = f'python_final_test_{user_id}_{course_id}' if (user_id and course_id) else (f'python_final_test_{course_id}' if course_id else 'python_final_test')
        saved = session.get(session_key) or {}
        by_id = {task.task_id: task for task in bank}
        saved_ids = saved.get('task_ids', [])
        tasks = [by_id[tid] for tid in saved_ids if tid in by_id]
        prev_attempts = []
        if user_id and course_id:
            from app.models import TheoryFinalTestAttempt
            prev_attempts = TheoryFinalTestAttempt.query.filter_by(
                user_id=user_id, course_id=course_id
            ).order_by(TheoryFinalTestAttempt.id.desc()).all()

        last_task_ids = set()
        all_history_ids = set()
        for att in prev_attempts:
            if not last_task_ids and att.task_ids:
                last_task_ids = set(att.task_ids)
            if att.task_ids:
                all_history_ids.update(att.task_ids)

        if not last_task_ids and saved.get('task_ids'):
            last_task_ids = set(saved.get('task_ids', []))
            all_history_ids.update(last_task_ids)

        retry = request.args.get('retry') == '1'
        already_passed = any(a.passed for a in prev_attempts) or bool(saved.get('passed'))
        can_retry = retry and not already_passed
        if len(tasks) != 20 or can_retry:
            tasks = build_programming_final_test(
                size=20,
                seed=seed,
                tasks=bank,
                previous_task_ids=last_task_ids,
                history_task_ids=all_history_ids,
                max_overlap=4,
            )
            session[session_key] = {
                'task_ids': [task.task_id for task in tasks],
                'attempted': False,
                'passed': already_passed,
                'score': max([a.score for a in prev_attempts], default=int(saved.get('score', 0))),
            }
        return jsonify({
            'success': True,
            'size': len(tasks),
            'bank': report,
            'locked': False,
            'progress': progress,
            'passed': any(a.passed for a in prev_attempts) or bool(session.get(session_key, {}).get('passed')),
            'score': max([a.score for a in prev_attempts], default=int(session.get(session_key, {}).get('score', 0))),
            'attempts_count': len(prev_attempts),
            'tasks': [
                {
                    'id': task.task_id,
                    'source': task.source,
                    'topic': task.topic,
                    'level': task.level,
                    'title': task.title,
                    'content_html': task.content_html,
                    'answer': task.answer,
                    'type': getattr(task, 'task_type', 'short_answer'),
                    'block': getattr(task, 'block', 1),
                    'block_title': getattr(task, 'block_title', ''),
                    'options': list(getattr(task, 'options', ())),
                    'matching_left': list(getattr(task, 'matching_left', ())),
                    'matching_right': list(getattr(task, 'matching_right', ())),
                    'explanation': getattr(task, 'explanation', ''),
                }
                for task in tasks
            ],
        })
    except ValueError as exc:
        logger.error('Банк программирования не прошёл проверку: %s', exc)
        return jsonify({'success': False, 'error': 'Банк заданий временно недоступен'}), 503
    except (OSError, json.JSONDecodeError) as exc:
        logger.error('Не удалось прочитать банк программирования: %s', exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Не удалось загрузить банк заданий'}), 503


@api_bp.route('/api/python-programming/final-test/grade', methods=['POST'])
@csrf.exempt
@login_required
def api_python_programming_final_test_grade():
    """Проверить введённые ответы итогового варианта на сервере и сохранить попытку."""
    from app.utils.python_programming_bank import grade_answers, load_programming_bank
    from core.db_models import moscow_now
    from app.models import TheoryFinalTestAttempt, Student, db

    payload = request.get_json(silent=True) or {}
    answers = payload.get('answers')
    course_id = payload.get('course_id')
    try:
        course_id = int(course_id)
    except (TypeError, ValueError):
        course_id = None
    if not isinstance(answers, dict):
        return jsonify({'success': False, 'error': 'answers должен быть объектом'}), 400
    user_id = current_user.id if current_user.is_authenticated else None
    session_key = f'python_final_test_{user_id}_{course_id}' if (user_id and course_id) else (f'python_final_test_{course_id}' if course_id else None)
    saved = session.get(session_key, {}) if session_key else {}
    allowed_ids = set(saved.get('task_ids', []))
    if len(allowed_ids) != 20:
        return jsonify({'success': False, 'error': 'Сначала открой свой итоговый вариант'}), 400
    answers = {task_id: value for task_id, value in answers.items() if task_id in allowed_ids}
    try:
        bank_tasks = load_programming_bank()
        result = grade_answers(answers, tasks=bank_tasks)
        passed = result['correct'] >= 18

        bank_by_id = {t.task_id: t for t in bank_tasks}
        block_names = {
            1: "Синтаксис, типы и арифметика",
            2: "Логика и ветвления",
            3: "Циклы for и while",
            4: "Строки, списки и функции",
        }
        block_scores = {
            str(b): {"correct": 0, "total": 0, "title": block_names.get(b, f"Блок {b}")}
            for b in (1, 2, 3, 4)
        }
        for det in result['details']:
            t_obj = bank_by_id.get(det['task_id'])
            b_key = str(getattr(t_obj, 'block', 1) if t_obj else 1)
            if b_key in block_scores:
                block_scores[b_key]['total'] += 1
                if det['is_correct']:
                    block_scores[b_key]['correct'] += 1

        student = Student.query.filter_by(user_id=current_user.id).first() if current_user.is_authenticated else None
        attempt_number = 1
        if current_user.is_authenticated and course_id:
            prev_count = TheoryFinalTestAttempt.query.filter_by(
                user_id=current_user.id, course_id=course_id
            ).count()
            attempt_number = prev_count + 1
            attempt_row = TheoryFinalTestAttempt(
                user_id=current_user.id,
                student_id=student.student_id if student else None,
                course_id=course_id,
                attempt_number=attempt_number,
                score=result['correct'],
                total=20,
                passed=passed,
                task_ids=saved.get('task_ids', []),
                answers=answers,
                details=result['details'],
                block_scores=block_scores,
                created_at=moscow_now(),
            )
            db.session.add(attempt_row)
            db.session.commit()

        new_achievement = None
        if passed and student:
            try:
                from app.utils.achievement_service import grant_achievement, ACHIEVEMENTS_REGISTRY
                if grant_achievement(student, 'secret_python_master', commit=True):
                    meta = ACHIEVEMENTS_REGISTRY.get('secret_python_master', {})
                    new_achievement = {
                        'key': 'secret_python_master',
                        'title': meta.get('title', 'Повелитель Питона'),
                        'desc': meta.get('desc', ''),
                        'icon': meta.get('icon', 'ph-crown'),
                        'xp_reward': meta.get('xp_reward', 50),
                        'is_secret': True,
                    }
            except Exception as ach_err:
                logger.warning('Не удалось выдать секретную ачивку secret_python_master: %s', ach_err)

        session[session_key] = {
            **saved,
            'attempted': True,
            'passed': passed or saved.get('passed', False),
            'score': max(result['correct'], saved.get('score', 0)),
        }
        return jsonify({
            'success': True,
            **result,
            'total': 20,
            'threshold': 18,
            'threshold_percent': 90,
            'passed': passed,
            'attempt_number': attempt_number,
            'block_scores': block_scores,
            'new_achievement': new_achievement,
        })
    except (OSError, json.JSONDecodeError) as exc:
        logger.error('Не удалось проверить ответы по программированию: %s', exc, exc_info=True)
        return jsonify({'success': False, 'error': 'Не удалось проверить ответы'}), 503

@api_bp.route('/api/audit-log', methods=['POST'])
@login_required
def api_audit_log():
    """API для логирования действий"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': 'No data provided'}), 400

        audit_logger.log(
            action=data.get('action', 'unknown'),
            entity=data.get('entity'),
            entity_id=data.get('entity_id'),
            status=data.get('status', 'success'),
            metadata=data.get('metadata', {}),
            duration_ms=data.get('duration_ms')
        )

        return jsonify({'success': True}), 200
    except Exception as e:
        logger.error(f'Error processing audit log: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@api_bp.route('/api/telemetry/batch', methods=['POST'])
@csrf.exempt
@login_required
def api_telemetry_batch():
    """Batch telemetry intake for hidden tracking."""
    try:
        data = request.get_json(silent=True) or {}
        events = data.get('events') if isinstance(data, dict) else None
        if not isinstance(events, list):
            return jsonify({'success': False, 'error': 'events must be array'}), 400
        accepted = 0
        event_types = []
        for ev in events[:500]:
            if not isinstance(ev, dict):
                continue
            accepted += 1
            et = ev.get('event_type')
            if et and len(event_types) < 20:
                event_types.append(str(et))
        if accepted:
            audit_logger.log(
                action='telemetry_event',
                entity='Telemetry',
                entity_id=None,
                status='success',
                metadata={
                    'accepted': accepted,
                    'event_types': event_types,
                    'page': request.path,
                },
            )
        return jsonify({'success': True, 'accepted': accepted})
    except Exception as e:
        logger.error(f'Error processing telemetry batch: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@api_bp.route('/api/user/<int:user_id>/lessons-remaining', methods=['POST'])
@login_required
def api_update_lessons_remaining(user_id):
    """Изменение количества оставшихся уроков"""
    from app.auth.rbac_utils import has_permission
    from app.utils.relationship_scope import can_user_access_student, is_creator_or_admin
    if not (current_user.is_creator() or current_user.is_admin() or current_user.is_tutor() or has_permission(current_user, 'tools.admin')):
        return jsonify({'success': False, 'error': 'Нет прав'}), 403
    if not is_creator_or_admin(current_user) and not has_permission(current_user, 'tools.admin'):
        if not can_user_access_student(current_user, student_user_id=user_id):
            return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403
        
    data = request.get_json() or {}
    delta = data.get('delta')
    set_to = data.get('set_to')
    reason = (data.get('reason') or '').strip()
    
    has_delta = isinstance(delta, int)
    has_set_to = isinstance(set_to, int)
    if not has_delta and not has_set_to:
        return jsonify({'success': False, 'error': 'Укажите новое количество уроков или изменение delta'}), 400
    if not reason:
        return jsonify({'success': False, 'error': 'Укажите причину изменения количества уроков'}), 400
        
    from app.models import UserSubscription
    sub = UserSubscription.query.filter_by(user_id=user_id, status='active').order_by(UserSubscription.ends_at.desc().nullslast(), UserSubscription.subscription_id.desc()).first()
    if not sub:
        sub = UserSubscription(
            user_id=user_id,
            plan_id=None,
            status='active',
            started_at=datetime.utcnow(),
            lessons_remaining=0,
        )
        db.session.add(sub)
        db.session.flush()
        
    before = sub.lessons_remaining
    if before is None:
        before = 0
        sub.lessons_remaining = 0
    if has_set_to:
        sub.lessons_remaining = max(0, int(set_to))
    else:
        sub.lessons_remaining += int(delta)
    if sub.lessons_remaining < 0:
        sub.lessons_remaining = 0
        
    try:
        db.session.commit()
        try:
            from app.telegram.notifications import notify_lesson_balance_changed
            notify_lesson_balance_changed(
                student_user_id=int(user_id),
                before=before,
                after=sub.lessons_remaining,
                reason=reason,
                source='manual',
            )
        except Exception:
            logger.warning('Failed to notify lesson balance change for user %s', user_id, exc_info=True)
        from app.utils.subscription_access import get_course_lesson_balance_summary
        balance_summary = get_course_lesson_balance_summary(user_id)
        return jsonify({
            'success': True,
            'new_count': sub.lessons_remaining,
            'course_balance_summary': {
                'courses': [
                    {
                        'key': course['key'],
                        'lessons_remaining': course['lessons_remaining'],
                        'is_unlimited': course['is_unlimited'],
                    }
                    for course in balance_summary['courses']
                ],
                'total_lessons': balance_summary['total_lessons'],
                'has_active_subscriptions': balance_summary['has_active_subscriptions'],
            },
        })
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@api_bp.route('/api/student/create', methods=['POST'])
@login_required
def api_student_create():
    """API для создания студента"""
    try:
        data = request.get_json() if request.is_json else request.form.to_dict()
        if not data.get('name'):
            return jsonify({'success': False, 'error': 'Имя ученика обязательно'}), 400

        platform_id = data.get('platform_id', '').strip() if data.get('platform_id') else None
        if platform_id:
            existing_student = Student.query.filter_by(platform_id=platform_id).first()
            if existing_student:
                return jsonify({'success': False, 'error': f'Ученик с ID "{platform_id}" уже существует! (Ученик: {existing_student.name})'}), 400

        school_class_value = normalize_school_class(data.get('school_class'))
        goal_text_value = data.get('goal_text').strip() if data.get('goal_text') else None
        programming_language_value = data.get('programming_language').strip() if data.get('programming_language') else None
        
        student = Student(
            name=data.get('name'),
            platform_id=platform_id,
            target_score=int(data.get('target_score')) if data.get('target_score') else None,
            deadline=data.get('deadline'),
            diagnostic_level=data.get('diagnostic_level'),
            preferences=data.get('preferences'),
            strengths=data.get('strengths'),
            weaknesses=data.get('weaknesses'),
            overall_rating=data.get('overall_rating'),
            description=data.get('description'),
            notes=data.get('notes'),
            category=data.get('category') if data.get('category') else None,
            school_class=school_class_value,
            goal_text=goal_text_value,
            programming_language=programming_language_value
        )
        
        if not platform_id:
            assign_platform_id_if_needed(student)
        
        db.session.add(student)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'Ученик {student.name} успешно добавлен!',
            'student': {
                'id': student.student_id,
                'name': student.name,
                'platform_id': student.platform_id,
                'category': student.category,
                'school_class': student.school_class,
                'goal_text': student.goal_text,
                'programming_language': student.programming_language
            }
        }), 201
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при создании студента через API: {e}')
        return jsonify({'success': False, 'error': 'Ошибка при создании студента'}), 500

@api_bp.route('/api/student/<int:student_id>/update', methods=['POST', 'PUT'])
@login_required
def api_student_update(student_id):
    """API для обновления студента"""
    try:
        from app.utils.relationship_scope import can_user_access_student, is_creator_or_admin
        if current_user.is_student() or current_user.is_parent():
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        student = Student.query.get_or_404(student_id)
        if not is_creator_or_admin(current_user) and not can_user_access_student(
            current_user, student_user_id=student.user_id, student_platform_id=student.student_id
        ):
            return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403
        data = request.get_json() if request.is_json else request.form.to_dict()

        if not data.get('name'):
            return jsonify({'success': False, 'error': 'Имя ученика обязательно'}), 400

        platform_id = data.get('platform_id', '').strip() if data.get('platform_id') else None
        if platform_id:
            existing_student = Student.query.filter_by(platform_id=platform_id).first()
            if existing_student and existing_student.student_id != student_id:
                return jsonify({'success': False, 'error': f'Ученик с ID "{platform_id}" уже существует! (Ученик: {existing_student.name})'}), 400

        school_class_value = normalize_school_class(data.get('school_class'))
        goal_text_value = data.get('goal_text').strip() if data.get('goal_text') else None
        programming_language_value = data.get('programming_language').strip() if data.get('programming_language') else None
        
        student.name = data.get('name')
        student.platform_id = platform_id
        student.target_score = int(data.get('target_score')) if data.get('target_score') else None
        student.deadline = data.get('deadline')
        student.diagnostic_level = data.get('diagnostic_level')
        student.preferences = data.get('preferences')
        student.strengths = data.get('strengths')
        student.weaknesses = data.get('weaknesses')
        student.overall_rating = data.get('overall_rating')
        student.description = data.get('description')
        if is_creator_or_admin(current_user):
            student.notes = data.get('notes')
        elif 'notes' in data:
            from app.models import TeacherStudentNote
            note_row = TeacherStudentNote.query.filter_by(
                teacher_id=current_user.id, student_id=student.student_id
            ).first()
            if not note_row:
                note_row = TeacherStudentNote(
                    teacher_id=current_user.id,
                    student_id=student.student_id,
                    notes=str(data.get('notes') or ''),
                )
                db.session.add(note_row)
            else:
                note_row.notes = str(data.get('notes') or '')
        student.category = data.get('category') if data.get('category') else None
        student.school_class = school_class_value
        student.goal_text = goal_text_value
        student.programming_language = programming_language_value

        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'Данные ученика {student.name} обновлены!',
            'student': {
                'id': student.student_id,
                'name': student.name,
                'platform_id': student.platform_id,
                'category': student.category,
                'school_class': student.school_class,
                'goal_text': student.goal_text,
                'programming_language': student.programming_language
            }
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при обновлении студента через API: {e}')
        return jsonify({'success': False, 'error': 'Ошибка при обновлении студента'}), 500

@api_bp.route('/api/student/<int:student_id>/private-notes', methods=['GET', 'POST'])
@login_required
def api_student_private_notes(student_id):
    """Приватные заметки конкретного преподавателя по ученику (MT-008)."""
    from app.models import TeacherStudentNote
    from app.utils.relationship_scope import can_user_access_student, is_creator_or_admin

    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    student = Student.query.get_or_404(student_id)
    if not is_creator_or_admin(current_user) and not can_user_access_student(
        current_user, student_user_id=student.user_id, student_platform_id=student.student_id
    ):
        return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403

    note_row = TeacherStudentNote.query.filter_by(
        teacher_id=current_user.id,
        student_id=student.student_id,
    ).first()

    if request.method == 'GET':
        if note_row is not None:
            notes_text = note_row.notes or ''
        elif current_user.is_creator():
            notes_text = student.notes or ''
        else:
            notes_text = ''
        return jsonify({
            'success': True,
            'student_id': student.student_id,
            'teacher_id': current_user.id,
            'notes': notes_text,
            'updated_at': note_row.updated_at.isoformat() if note_row and note_row.updated_at else None,
        }), 200

    data = request.get_json(silent=True) or request.form or {}
    notes_text = str(data.get('notes') or '')
    if note_row is None:
        note_row = TeacherStudentNote(
            teacher_id=current_user.id,
            student_id=student.student_id,
            notes=notes_text,
        )
        db.session.add(note_row)
    else:
        note_row.notes = notes_text
    db.session.commit()
    return jsonify({
        'success': True,
        'student_id': student.student_id,
        'teacher_id': current_user.id,
        'notes': note_row.notes,
        'updated_at': note_row.updated_at.isoformat() if note_row.updated_at else None,
    }), 200


@api_bp.route('/api/student/<int:student_id>/delete', methods=['POST', 'DELETE'])
@login_required
def api_student_delete(student_id):
    """API для удаления студента"""
    try:
        from app.utils.relationship_scope import can_user_access_student, is_creator_or_admin
        if current_user.is_student() or current_user.is_parent():
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        student = Student.query.get_or_404(student_id)
        if not is_creator_or_admin(current_user) and not can_user_access_student(
            current_user, student_user_id=student.user_id, student_platform_id=student.student_id
        ):
            return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403
        student_name = student.name
        db.session.delete(student)
        db.session.commit()

        return jsonify({
            'success': True,
            'message': f'Ученик {student_name} удален'
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при удалении студента через API: {e}')
        return jsonify({'success': False, 'error': 'Ошибка при удалении студента'}), 500

@api_bp.route('/api/global-search', methods=['GET'])
@login_required
def api_global_search():
    """Глобальный поиск по доступным пользователю сущностям платформы."""
    query = request.args.get('q', '').strip()
    if not query or len(query) < 2:
        return jsonify({
            'success': False,
            'error': 'Минимум 2 символа для поиска'
        }), 400
    
    results = {
        'students': [],
        'lessons': [],
        'assignments': [],
        'tasks': [],
        'courses': [],
        'theory': [],
        'materials': [],
        'files': [],
    }
    
    try:
        search_pattern = f'%{query}%'
        scope = get_user_scope(current_user)
        can_see_all = bool(scope.get('can_see_all'))
        scoped_student_user_ids = [int(value) for value in (scope.get('student_user_ids') or scope.get('student_ids') or []) if str(value).isdigit()]
        scoped_student_pk_ids = [int(value) for value in (scope.get('student_pk_ids') or []) if str(value).isdigit()]
        scoped_student_ids = scoped_student_pk_ids

        def apply_student_scope(query_obj):
            if can_see_all:
                return query_obj
            scope_filters = [Student.mentor_id == current_user.id]
            if scoped_student_pk_ids:
                scope_filters.append(Student.student_id.in_(scoped_student_pk_ids))
            if scoped_student_user_ids:
                scope_filters.append(Student.user_id.in_(scoped_student_user_ids))
            return query_obj.filter(or_(*scope_filters))

        def apply_lesson_scope(query_obj):
            if can_see_all:
                return query_obj
            if current_user.is_tutor():
                return query_obj.filter(Lesson.teacher_id == current_user.id)
            if scoped_student_pk_ids:
                return query_obj.filter(Lesson.student_id.in_(scoped_student_pk_ids))
            return query_obj.filter(False)
        filters = [
            Student.name.ilike(search_pattern),
            Student.category.ilike(search_pattern)
        ]
        
        if query.startswith('#'):
            platform_id_query = query[1:].strip()
            if platform_id_query:
                filters.append(Student.platform_id.ilike(f'%{platform_id_query}%'))
        else:
            filters.append(Student.platform_id.ilike(search_pattern))
            try:
                student_id_num = int(query)
                if current_user.id != student_id_num:
                    filters.append(Student.student_id == student_id_num)
            except ValueError:
                pass
        
        from app.utils.qa_visibility import (
            apply_active_lesson_user_filter,
            apply_active_student_user_filter,
            apply_assignment_qa_filter,
            apply_lesson_qa_filter,
            apply_student_qa_filter,
            is_lesson_qa,
            is_student_qa,
        )
        students = apply_active_student_user_filter(
            apply_student_qa_filter(
                apply_student_scope(Student.query.filter(or_(*filters))),
                actor=current_user,
            )
        ).limit(10).all()

        for student in students:
            results['students'].append({
                'id': student.student_id,
                'name': student.name,
                'category': student.category,
                'platform_id': student.platform_id,
                'is_active': student.is_active,
                'is_qa': is_student_qa(student),
                'url': url_for('students.student_profile', student_id=student.student_id)
            })

        lesson_query = Lesson.query
        try:
            lesson_id = int(query)
            lesson_query = lesson_query.filter(Lesson.lesson_id == lesson_id)
        except ValueError:
            lesson_query = lesson_query.filter(
                or_(
                    Lesson.topic.ilike(search_pattern),
                    Lesson.notes.ilike(search_pattern),
                    Lesson.homework.ilike(search_pattern)
                )
            )
        lessons = apply_active_lesson_user_filter(
            apply_lesson_qa_filter(
                apply_lesson_scope(lesson_query),
                actor=current_user,
            )
        ).limit(8).all()

        for lesson in lessons:
            results['lessons'].append({
                'id': lesson.lesson_id,
                'student_name': lesson.student.name if lesson.student else 'Неизвестно',
                'student_id': lesson.student_id,
                'topic': lesson.topic,
                'date': lesson.lesson_date.strftime('%d.%m.%Y %H:%M') if lesson.lesson_date else None,
                'status': lesson.status,
                'is_qa': is_lesson_qa(lesson),
                'url': url_for('lessons.lesson_edit', lesson_id=lesson.lesson_id)
            })

        assignment_query = apply_assignment_qa_filter(Assignment.query, actor=current_user)
        try:
            assignment_id = int(query)
            assignment_query = assignment_query.filter(Assignment.assignment_id == assignment_id)
        except ValueError:
            assignment_query = assignment_query.filter(
                or_(
                    Assignment.title.ilike(search_pattern),
                    Assignment.description.ilike(search_pattern),
                    Assignment.assignment_type.ilike(search_pattern),
                )
            )
        if not can_see_all:
            assignment_scope = [Assignment.created_by_id == current_user.id]
            if scoped_student_ids:
                assignment_scope.append(Assignment.lesson.has(Lesson.student_id.in_(scoped_student_ids)))
            assignment_query = assignment_query.filter(or_(*assignment_scope))
        for assignment in assignment_query.order_by(Assignment.updated_at.desc()).limit(8).all():
            results['assignments'].append({
                'id': assignment.assignment_id,
                'title': assignment.title,
                'description': assignment.description or '',
                'assignment_type': assignment.assignment_type,
                'deadline': assignment.deadline.strftime('%d.%m.%Y') if assignment.deadline else None,
                'url': url_for('assignments.assignment_view', assignment_id=assignment.assignment_id)
            })
        
        try:
            task_id = int(query)
            task_query = Tasks.query.filter(
                or_(
                    Tasks.task_id == task_id,
                    Tasks.site_task_id == task_id
                )
            )
        except ValueError:
            task_query = Tasks.query.filter(
                Tasks.content_html.ilike(search_pattern)
            )
        tasks = task_query.limit(8).all()
        
        for task in tasks:
            results['tasks'].append({
                'id': task.task_id,
                'site_task_id': task.site_task_id,
                'task_number': task.task_number,
                'content_preview': task.content_html[:200] + '...' if task.content_html and len(task.content_html) > 200 else (task.content_html or ''),
                'url': url_for('task_generator.generate_results', task_id=task.task_id)
            })

        course_query = Course.query.filter(Course.is_active.is_(True))
        try:
            course_query = course_query.filter(Course.id == int(query))
        except ValueError:
            course_query = course_query.filter(or_(Course.title.ilike(search_pattern), Course.slug.ilike(search_pattern)))
        for course in course_query.order_by(Course.title.asc()).limit(8).all():
            results['courses'].append({
                'id': course.id,
                'title': course.title,
                'slug': course.slug,
                'url': '/courses'
            })

        theory_query = TheoryBlock.query.filter(
            or_(
                TheoryBlock.title.ilike(search_pattern),
                TheoryBlock.description.ilike(search_pattern),
                TheoryBlock.content.ilike(search_pattern),
            )
        )
        try:
            theory_query = TheoryBlock.query.filter(TheoryBlock.task_number == int(query))
        except ValueError:
            pass
        for block in theory_query.order_by(TheoryBlock.position.asc()).limit(8).all():
            results['theory'].append({
                'id': block.id,
                'title': block.title or f'Теория по заданию №{block.task_number}',
                'task_number': block.task_number,
                'url': url_for('theory.theory_view_block', block_id=block.id, course_id=block.course_id)
            })

        material_query = LibraryMaterial.query.filter(
            or_(
                LibraryMaterial.title.ilike(search_pattern),
                LibraryMaterial.description.ilike(search_pattern),
                LibraryMaterial.filename.ilike(search_pattern),
                LibraryMaterial.tags.ilike(search_pattern),
            )
        )
        if not can_see_all:
            material_query = material_query.filter(LibraryMaterial.teacher_id == current_user.id)
        for material in material_query.order_by(LibraryMaterial.created_at.desc()).limit(8).all():
            results['materials'].append({
                'id': material.id,
                'title': material.title,
                'filename': material.original_filename or material.filename,
                'category': material.category,
                'url': '/workspace/files'
            })

        file_query = StudentWorkspaceFile.query.filter(
            or_(
                StudentWorkspaceFile.original_filename.ilike(search_pattern),
                StudentWorkspaceFile.current_filename.ilike(search_pattern),
            )
        )
        if not can_see_all:
            file_scope = [StudentWorkspaceFile.user_id == current_user.id]
            if scoped_student_ids:
                file_scope.append(StudentWorkspaceFile.user_id.in_(scoped_student_ids))
            file_query = file_query.filter(or_(*file_scope))
        for workspace_file in file_query.order_by(StudentWorkspaceFile.updated_at.desc()).limit(8).all():
            results['files'].append({
                'id': workspace_file.id,
                'title': workspace_file.original_filename or workspace_file.current_filename,
                'context_type': workspace_file.context_type,
                'url': '/workspace/files'
            })
        
        return jsonify({
            'success': True,
            'results': results,
            'total': sum(len(items) for items in results.values())
        })
    except Exception as e:
        logger.error(f"Ошибка при глобальном поиске: {e}", exc_info=True)
        return jsonify({
            'success': False,
            'error': str(e)
        }), 500

@api_bp.route('/api/telegram/generate_auth_code', methods=['POST'])
@login_required
def generate_telegram_auth_code():
    """Генерация кода привязки к Telegram с обратной совместимостью."""
    res = api_telegram_link_code()
    if isinstance(res, tuple):
        resp, status = res
    else:
        resp, status = res, 200
    if status == 200:
        data = resp.get_json() or {}
        data['expires_in_minutes'] = 15
        data['instructions'] = f"Отправьте этот код боту в Telegram: {data.get('code')}"
        return jsonify(data), 200
    return resp, status


@api_bp.route('/api/lessons/balance/adjust', methods=['POST'])
@login_required
def api_lesson_create():
    """API для создания урока"""
    from app.utils.relationship_scope import can_user_access_student, is_creator_or_admin
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
        
    try:
        data = request.get_json() if request.is_json else request.form.to_dict()

        requested_status = str(data.get('status') or 'planned').strip().lower()
        if requested_status != 'planned':
            return jsonify({
                'success': False,
                'error': 'Новый урок создаётся только в статусе «Запланирован». Для старта или завершения используйте штатные действия урока.',
            }), 400

        if not data.get('student_id'):
            return jsonify({'success': False, 'error': 'ID студента обязателен'}), 400
        if not data.get('lesson_date'):
            return jsonify({'success': False, 'error': 'Дата урока обязательна'}), 400

        target_student_id = int(data.get('student_id'))
        target_student = Student.query.get(target_student_id)
        if not target_student:
            return jsonify({'success': False, 'error': 'Ученик не найден'}), 404
        if not is_creator_or_admin(current_user) and not can_user_access_student(
            current_user, student_user_id=target_student.user_id, student_platform_id=target_student.student_id
        ):
            return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403

        try:
            if isinstance(data.get('lesson_date'), str):
                lesson_date = datetime.fromisoformat(data['lesson_date'].replace('Z', '+00:00'))
            else:
                lesson_date = data.get('lesson_date')
        except Exception as e:
            return jsonify({'success': False, 'error': f'Неверный формат даты: {str(e)}'}), 400

        from app.lessons.forms import ensure_introductory_without_homework
        from app.models import MOSCOW_TZ
        
        lesson_type = data.get('lesson_type', 'regular')
        homework_status_value = data.get('homework_status', 'not_assigned')
        homework_value = data.get('homework')
        if lesson_type == 'introductory':
            homework_value = ''
            homework_status_value = 'not_assigned'

        lesson = Lesson(
            student_id=target_student_id,
            teacher_id=current_user.id,
            lesson_type=lesson_type,
            lesson_date=lesson_date,
            duration=int(data.get('duration', 60)),
            status='planned',
            topic=data.get('topic'),
            notes=data.get('notes'),
            homework=homework_value,
            homework_status=homework_status_value
        )
        db.session.add(lesson)
        db.session.commit()

        try:
            student = Student.query.get(lesson.student_id)
            if student and lesson.status == 'planned':
                date_str = lesson.lesson_date.strftime('%d.%m.%Y %H:%M') if lesson.lesson_date else ''
                notify_student_and_parents(
                    student,
                    kind='lesson_scheduled',
                    title='Новый урок запланирован',
                    body=(lesson.topic or '').strip() or None,
                    link_url=_absolute_app_url(url_for('lessons.lesson_view', lesson_id=lesson.lesson_id)),
                    meta={'lesson_id': lesson.lesson_id, 'date': date_str, 'topic': lesson.topic or ''},
                )
                try:
                    db.session.commit()
                except Exception as e:
                    db.session.rollback()
                    logger.warning(f"Could not commit lesson_scheduled notification (api): {e}")
        except Exception as e:
            logger.warning(f"Failed to notify about lesson_scheduled (api_lesson_create): {e}")

        return jsonify({
            'success': True,
            'message': 'Урок успешно создан!',
            'lesson': {
                'id': lesson.lesson_id,
                'student_id': lesson.student_id,
                'lesson_date': lesson.lesson_date.isoformat() if lesson.lesson_date else None,
                'duration': lesson.duration,
                'status': lesson.status
            }
        }), 201
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при создании урока через API: {e}')
        return jsonify({'success': False, 'error': 'Ошибка при создании урока'}), 500

@api_bp.route('/api/templates', methods=['GET'])
@login_required
def api_templates():
    """API для получения списка шаблонов"""
    try:
        from app.models import TaskTemplate
        from app.utils.relationship_scope import is_creator_or_admin
        if current_user.is_student() or current_user.is_parent():
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        
        template_type = request.args.get('type', '')
        category = request.args.get('category', '')
        
        query = TaskTemplate.query.filter_by(is_active=True)
        if not is_creator_or_admin(current_user):
            query = query.filter(TaskTemplate.created_by == current_user.id)
        
        if template_type:
            query = query.filter_by(template_type=template_type)
        
        if category:
            query = query.filter_by(category=category)
        
        templates = query.options(
            db.joinedload(TaskTemplate.template_tasks)
        ).order_by(TaskTemplate.created_at.desc()).all()
        
        return jsonify({
            'success': True,
            'templates': [{
                'id': t.template_id,
                'name': t.name,
                'description': t.description,
                'type': t.template_type,
                'category': t.category,
                'task_count': len(t.template_tasks) if t.template_tasks else 0
            } for t in templates]
        })
    except Exception as e:
        logger.error(f'Ошибка при получении шаблонов через API: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500



def _telegram_bot_username() -> str:
    env_name = (os.environ.get('ENVIRONMENT') or os.environ.get('FLASK_ENV') or '').lower()
    if env_name in ('local', 'dev', 'development'):
        uname = (
            os.environ.get('TELEGRAM_DEV_BOT_USERNAME')
            or os.environ.get('TELEGRAM_BOT_USERNAME')
            or ''
        ).strip().lstrip('@')
        if uname:
            return uname
    return (
        os.environ.get('TELEGRAM_BOT_USERNAME')
        or os.environ.get('TELEGRAM_DEV_BOT_USERNAME')
        or ''
    ).strip().lstrip('@')


@api_bp.route('/api/telegram/link-code', methods=['POST'])
@login_required
@limiter.limit('10 per minute')
def api_telegram_link_code():
    """Генерация одноразового кода и deep-link токена для привязки Telegram аккаунта"""
    try:
        profile = current_user.profile
        if not profile:
            profile = UserProfile(user_id=current_user.id)
            db.session.add(profile)
        
        code = f"BS-{secrets.token_hex(4).upper()}"
        # До 64 символов для параметра ?start= (Telegram)
        link_token = secrets.token_hex(24)  # 48 hex
        profile.telegram_link_code = code
        profile.telegram_link_code_expires = datetime.utcnow() + timedelta(minutes=15)
        profile.telegram_link_token = link_token
        profile.telegram_link_token_expires = datetime.utcnow() + timedelta(minutes=15)
        
        db.session.commit()

        bot_username = _telegram_bot_username()
        deep_link = (
            f'https://t.me/{bot_username}?start={link_token}' if bot_username else None
        )
        
        return jsonify({
            'success': True,
            'code': code,
            'link_token': link_token,
            'deep_link': deep_link,
            'bot_username': bot_username or None,
            'expires_in': 900  # 15 минут в секундах
        })
    except Exception as e:
        db.session.rollback()
        logger.error('Ошибка при генерации Telegram кода: %s', type(e).__name__)
        return jsonify({'success': False, 'error': 'generation_failed'}), 500


@api_bp.route('/api/telegram/link-bot', methods=['POST'])
def api_telegram_link_bot():
    """Привязка Telegram аккаунта ботом по коду /link или по deep-link токену ?start="""
    from app.telegram.linking import (TelegramLinkConflict, TelegramLinkInvalid, link_telegram_identity,
                                      lock_link_profile)
    from sqlalchemy.exc import IntegrityError
    try:
        expected = (os.environ.get('BOT_INTERNAL_TOKEN') or '').strip()
        provided = (request.headers.get('X-Bot-Token') or '').strip()
        if not expected or not secrets.compare_digest(provided, expected):
            return jsonify({'success': False, 'error': 'unauthorized'}), 401

        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': 'invalid_payload'}), 400
        code = data.get('code') or ''
        link_token = data.get('link_token') or data.get('start_payload') or ''
        chat_id = data.get('chat_id')
        telegram_id = data.get('telegram_id') or ''

        if (not all(isinstance(v, str) for v in (code, link_token, telegram_id))
                or not (type(chat_id) is int or (isinstance(chat_id, str) and chat_id.isascii() and chat_id.isdigit()))):
            return jsonify({'success': False, 'error': 'invalid_payload'}), 400
        code, link_token, telegram_id = code.strip(), link_token.strip(), telegram_id.strip() or None
        if bool(code) == bool(link_token) or (telegram_id and len(telegram_id) > 100):
            return jsonify({'success': False, 'error': 'invalid_payload'}), 400

        try:
            chat_id = int(chat_id)
            if not 0 < chat_id < 2**63:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            return jsonify({'success': False, 'error': 'invalid_chat_id'}), 400

        from app.telegram.sessions import ecosystem_enabled, rate_allowed, SessionUnavailable
        if ecosystem_enabled():
            try:
                if (not rate_allowed('link_api', str(chat_id), limit=5, seconds=60)
                        or not rate_allowed('link_api_global', 'all', limit=300, seconds=60)):
                    return jsonify({'success': False, 'error': 'rate_limited'}), 429
            except SessionUnavailable:
                return jsonify({'success': False, 'error': 'temporarily_unavailable'}), 503

        profile = lock_link_profile(db.session, code=code or None, token=link_token or None)
        existing = UserProfile.query.filter_by(telegram_chat_id=chat_id).first()
        if existing and existing.user_id != profile.user_id:
            db.session.rollback()
            return jsonify({'success': False, 'error': 'already_linked'}), 409

        link_telegram_identity(
            db.session,
            user=profile.user,
            profile=profile,
            chat_id=chat_id,
            telegram_username=telegram_id,
        )

        db.session.commit()

        return jsonify({'success': True}), 200
    except TelegramLinkInvalid as exc:
        db.session.rollback()
        return jsonify({'success': False, 'error': exc.reason}), 410 if exc.reason == 'expired_code' else 404
    except (TelegramLinkConflict, IntegrityError):
        db.session.rollback()
        return jsonify({'success': False, 'error': 'already_linked'}), 409
    except Exception as e:
        db.session.rollback()
        logger.error('Ошибка при привязке Telegram ботом: %s', type(e).__name__)
        return jsonify({'success': False, 'error': 'link_failed'}), 500


@api_bp.route('/api/telegram/unlink', methods=['POST'])
@login_required
def api_telegram_unlink():
    """Отвязка Telegram аккаунта"""
    try:
        profile = current_user.profile
        from app.telegram.linking import telegram_identity_can_revoke, unlink_telegram_identity
        if not telegram_identity_can_revoke(current_user, profile):
            return jsonify({'success': False, 'error': 'Telegram не привязан'}), 400
        
        unlink_telegram_identity(db.session, user=current_user, profile=profile)
        
        db.session.commit()
        
        return jsonify({
            'success': True,
            'message': 'Telegram отвязан'
        })
    except Exception as e:
        db.session.rollback()
        logger.error('Ошибка при отвязке Telegram: %s', type(e).__name__)
        return jsonify({'success': False, 'error': 'unlink_failed'}), 500


@api_bp.route('/api/telegram/toggle-notifications', methods=['POST'])
@login_required
def api_telegram_toggle_notifications():
    """Включение/выключение Telegram уведомлений"""
    try:
        profile = current_user.profile
        if not profile:
            profile = UserProfile(user_id=current_user.id)
            db.session.add(profile)
        
        data = request.get_json(silent=True)
        if data is None and not request.is_json:
            data = {}
        if not isinstance(data, dict) or ('enabled' in data and type(data['enabled']) is not bool):
            db.session.rollback()
            return jsonify({'success': False, 'error': 'invalid_payload'}), 400
        default_val = profile.telegram_notifications_enabled if profile.telegram_notifications_enabled is not None else True
        enabled = data.get('enabled', not default_val)
        
        profile.telegram_notifications_enabled = bool(enabled)
        db.session.commit()
        
        return jsonify({
            'success': True,
            'enabled': profile.telegram_notifications_enabled
        })
    except Exception as e:
        db.session.rollback()
        logger.error('Ошибка при переключении уведомлений: %s', type(e).__name__)
        return jsonify({'success': False, 'error': 'preferences_failed'}), 500


@api_bp.route('/api/telegram/status', methods=['GET'])
@login_required
def api_telegram_status():
    """Получение статуса привязки Telegram"""
    try:
        profile = current_user.profile
        from app.telegram.linking import telegram_identity_is_linked
        
        linked = telegram_identity_is_linked(current_user, profile)
        chat_id = (profile.telegram_chat_id if profile else None) or getattr(current_user, 'telegram_chat_id', None) or getattr(current_user, 'telegram_id', None)
        
        notifications_enabled = True
        if profile and profile.telegram_notifications_enabled is not None:
            notifications_enabled = profile.telegram_notifications_enabled

        return jsonify({
            'success': True,
            'linked': linked,
            'chat_id': chat_id,
            'notifications_enabled': notifications_enabled
        })
    except Exception as e:
        logger.error(f'Ошибка при получении статуса Telegram: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@api_bp.route('/api/analytics/summary')
@login_required
def api_analytics_summary():
    """
    Рейтинги по узлам знаний и прогноз первичного балла ЕГЭ для текущего пользователя
    (или для ученика, если передан student_id и есть доступ).
    """
    def _safe_isoformat(dt):
        return dt.isoformat() if (dt and hasattr(dt, 'isoformat')) else None

    try:
        from app.analytics import AnalyticsEngine
        from app.analytics.mmr_config import get_mmr_config
        from core.db_models import UserMastery, KnowledgeNode, Subject, Tasks, UserTaskMMR, RematchQueue

        user_id = current_user.id
        student_id = request.args.get('student_id', type=int)
        if student_id:
            scope = get_user_scope(current_user)
            if not scope['can_see_all']:
                # scope['student_ids'] — это User.id учеников; нужны Student.student_id
                allowed_user_ids = scope.get('student_ids') or []
                allowed_student_ids = [s.student_id for s in Student.query.filter(Student.user_id.in_(allowed_user_ids)).all()]
                if student_id not in allowed_student_ids:
                    return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
            student = Student.query.get(student_id)
            if not student or not student.user_id:
                return jsonify({'success': False, 'error': 'Ученик не найден или не привязан к пользователю'}), 404
            user_id = student.user_id

        course_id = request.args.get('course_id', type=int)
        if course_id:
            course = Course.query.get(course_id)
            if course:
                subject = AnalyticsEngine._subject_from_course(course_id)
            else:
                subject = None
        else:
            subject = None
        if not subject:
            subject = Subject.query.filter_by(slug='kege').first()
        if not subject:
            return jsonify({
                'success': True,
                'nodes': [],
                'predicted_primary_score': 0,
                'subject': None,
            })

        all_nodes = KnowledgeNode.query.filter_by(subject_id=subject.id).order_by(KnowledgeNode.id).all()
        node_ids = [n.id for n in all_nodes]
        task_numbers_by_node = {}
        if node_ids:
            for t in Tasks.query.filter(
                Tasks.knowledge_node_id.in_(node_ids),
                Tasks.is_active.is_(True),
            ).all():
                if t.knowledge_node_id and t.knowledge_node_id not in task_numbers_by_node:
                    task_numbers_by_node[t.knowledge_node_id] = t.task_number
        code_to_task = {}
        try:
            data_path = os.path.join(os.path.dirname(__file__), '..', '..', 'data', 'analytics_kege_difficulty.json')
            if os.path.isfile(data_path):
                with open(data_path, 'r', encoding='utf-8') as f:
                    for row in json.load(f):
                        code_to_task[row.get('node_code')] = row.get('task_number')
        except Exception:
            pass
        masteries = {m.node_id: m for m in UserMastery.query.filter_by(user_id=user_id).all()}
        task_mmr = {m.task_type: m for m in UserTaskMMR.query.filter_by(user_id=user_id).all()}
        calibration_cfg = (get_mmr_config() or {}).get('calibration', {})
        first_stage_tasks = int(calibration_cfg.get('first_stage_tasks', 5))
        second_stage_tasks = int(calibration_cfg.get('second_stage_tasks', 10))
        first_stage_multiplier = float(calibration_cfg.get('first_stage_multiplier', 3.0))
        second_stage_multiplier = float(calibration_cfg.get('second_stage_multiplier', 2.0))
        rematch_by_type = {}
        for rq in RematchQueue.query.filter_by(user_id=user_id, status='pending').all():
            rematch_by_type[int(rq.task_type or 0)] = rematch_by_type.get(int(rq.task_type or 0), 0) + 1
        by_node = []
        for n in all_nodes:
            m = masteries.get(n.id)
            task_num = task_numbers_by_node.get(n.id) or code_to_task.get(n.code)
            mmr_for_task = task_mmr.get(int(task_num or 0))
            solved_count = int(mmr_for_task.solved_count or 0) if mmr_for_task else 0
            if solved_count < first_stage_tasks:
                calibration_multiplier = first_stage_multiplier
            elif solved_count < second_stage_tasks:
                calibration_multiplier = second_stage_multiplier
            else:
                calibration_multiplier = 1.0
            calibration_remaining = max(0, second_stage_tasks - solved_count)
            by_node.append({
                'node_code': n.code,
                'node_name': n.name,
                'task_number': task_num,
                'base_rating': n.base_rating,
                'exam_points': n.exam_points,
                'rating': round(m.rating, 1) if m else AnalyticsEngine.INITIAL_RATING,
                'task_mmr': round(mmr_for_task.mmr, 1) if mmr_for_task else AnalyticsEngine.INITIAL_RATING,
                'calibration_multiplier': calibration_multiplier,
                'calibration_remaining': calibration_remaining,
                'calibration_solved_count': solved_count,
                'rematch_pending': int(rematch_by_type.get(int(task_num or 0), 0)),
                'volatility': round(m.volatility, 1) if m else 350.0,
                'streak_days': (m.streak_days or 0) if m else 0,
                'last_practiced_at': _safe_isoformat(m.last_practiced_at if m else None),
            })

        # Fallback: if analytics nodes are not seeded in DB, still build a full 1..27 view
        # from available tasks and per-task MMR so UI is never empty.
        if not by_node:
            task_numbers = []
            tn_rows = (
                db.session.query(Tasks.task_number)
                .filter(Tasks.is_active.is_(True), Tasks.task_number.isnot(None))
                .distinct()
                .order_by(Tasks.task_number.asc())
                .all()
            )
            task_numbers = [int(r[0]) for r in tn_rows if r and r[0] is not None]
            for task_num in task_numbers:
                mmr_for_task = task_mmr.get(int(task_num))
                solved_count = int(mmr_for_task.solved_count or 0) if mmr_for_task else 0
                if solved_count < first_stage_tasks:
                    calibration_multiplier = first_stage_multiplier
                elif solved_count < second_stage_tasks:
                    calibration_multiplier = second_stage_multiplier
                else:
                    calibration_multiplier = 1.0
                calibration_remaining = max(0, second_stage_tasks - solved_count)
                by_node.append({
                    'node_code': f'TASK-{task_num}',
                    'node_name': f'Задание {task_num}',
                    'task_number': task_num,
                    'base_rating': 1500,
                    'exam_points': 1,
                    'rating': round(mmr_for_task.mmr, 1) if mmr_for_task else AnalyticsEngine.INITIAL_RATING,
                    'task_mmr': round(mmr_for_task.mmr, 1) if mmr_for_task else AnalyticsEngine.INITIAL_RATING,
                    'calibration_multiplier': calibration_multiplier,
                    'calibration_remaining': calibration_remaining,
                    'calibration_solved_count': solved_count,
                    'rematch_pending': int(rematch_by_type.get(int(task_num), 0)),
                    'volatility': 350.0,
                    'streak_days': 0,
                    'last_practiced_at': None,
                })
        by_node.sort(key=lambda x: (x['task_number'] is None, x['task_number'] or 0))
        predicted = AnalyticsEngine.predict_exam_score(user_id, subject_id=subject.id, course_id=course_id)

        grading_info = None
        course_slug = None
        if course_id:
            course_obj = Course.query.get(course_id)
            if course_obj:
                course_slug = course_obj.slug
            from app.models import GradingScale
            scales = GradingScale.query.filter_by(course_id=course_id).order_by(GradingScale.min_primary).all()
            if scales:
                grading_info = {
                    'scales': [{'min': s.min_primary, 'max': s.max_primary, 'grade': s.final_grade, 'label': s.label} for s in scales],
                    'max_primary': max(s.max_primary for s in scales),
                }

        return jsonify({
            'success': True,
            'subject': {'id': subject.id, 'slug': subject.slug, 'name': subject.name},
            'nodes': by_node,
            'predicted_primary_score': predicted,
            'grading': grading_info,
            'course_slug': course_slug,
        })
    except Exception as e:
        logger.error(f'Ошибка api/analytics/summary: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@api_bp.route('/api/analytics/calibration/reset', methods=['POST'])
@login_required
def api_analytics_calibration_reset():
    """Reset per-task calibration progress without changing current MMR."""
    try:
        from app.analytics import AnalyticsEngine
        from app.analytics.mmr_config import get_mmr_config
        from core.db_models import UserTaskMMR

        data = request.get_json(silent=True) or {}
        student_id = data.get('student_id', None)
        task_number = data.get('task_number', None)
        if student_id is None or task_number is None:
            return jsonify({'success': False, 'error': 'student_id и task_number обязательны'}), 400
        try:
            student_id = int(student_id)
            task_number = int(task_number)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Некорректные student_id/task_number'}), 400

        scope = get_user_scope(current_user)
        if not scope['can_see_all']:
            allowed_user_ids = scope.get('student_ids') or []
            allowed_student_ids = [s.student_id for s in Student.query.filter(Student.user_id.in_(allowed_user_ids)).all()]
            if student_id not in allowed_student_ids:
                return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403

        student = Student.query.get(student_id)
        if not student or not student.user_id:
            return jsonify({'success': False, 'error': 'Ученик не найден'}), 404

        user_id = int(student.user_id)
        row = UserTaskMMR.query.filter_by(user_id=user_id, task_type=task_number).first()
        if not row:
            row = UserTaskMMR(
                user_id=user_id,
                task_type=task_number,
                mmr=float(AnalyticsEngine.INITIAL_RATING),
                solved_count=0,
            )
            db.session.add(row)
        else:
            row.solved_count = 0

        db.session.commit()

        calibration_cfg = (get_mmr_config() or {}).get('calibration', {})
        first_stage_multiplier = float(calibration_cfg.get('first_stage_multiplier', 3.0))
        second_stage_tasks = int(calibration_cfg.get('second_stage_tasks', 10))
        return jsonify({
            'success': True,
            'task_number': task_number,
            'calibration_multiplier': first_stage_multiplier,
            'calibration_remaining': second_stage_tasks,
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка /api/analytics/calibration/reset: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@api_bp.route('/api/me/timezone', methods=['POST'])
@login_required
def api_me_timezone():
    """Сохранить режим часового пояса и/или IANA; при auto — обновить UserProfiles.timezone из браузера."""
    try:
        from app.utils.timezone import is_valid_timezone, canonical_timezone_name
        from app.utils.datetime_utc import effective_timezone_name

        data = request.get_json(silent=True) or {}
        browser = (data.get('browser_iana') or '').strip()
        mode = (data.get('timezone_mode') or '').strip().lower()
        iana = (data.get('timezone_iana') or '').strip()

        if mode in ('auto', 'manual'):
            current_user.timezone_mode = mode

        selected_timezone = None
        if iana:
            if not is_valid_timezone(iana):
                return jsonify({'success': False, 'error': 'Некорректный часовой пояс IANA'}), 400
            selected_timezone = canonical_timezone_name(iana)[:64]
            current_user.timezone_iana = selected_timezone
            current_user.timezone_mode = 'manual'
        elif browser and is_valid_timezone(browser) and mode == 'auto':
            # For auto mode, only update if user doesn't have an explicit manual selection
            if getattr(current_user, 'timezone_mode', 'auto') != 'manual':
                selected_timezone = canonical_timezone_name(browser)[:64]
                current_user.timezone_iana = selected_timezone

        prof = UserProfile.query.filter_by(user_id=current_user.id).first()
        if selected_timezone and prof:
            prof.timezone = selected_timezone[:50]

        db.session.commit()
        return jsonify({'success': True, 'effective': effective_timezone_name(current_user)})
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка /api/me/timezone: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@api_bp.route('/api/analytics/history')
@login_required
def api_analytics_history():
    """Detailed rating history for student and teacher analytics views."""
    try:
        from core.db_models import AnalyticsEvent, Submission, Answer

        user_id = current_user.id
        student_id = request.args.get('student_id', type=int)
        if student_id:
            scope = get_user_scope(current_user)
            if not scope['can_see_all']:
                allowed_user_ids = scope.get('student_ids') or []
                allowed_student_ids = [s.student_id for s in Student.query.filter(Student.user_id.in_(allowed_user_ids)).all()]
                if student_id not in allowed_student_ids:
                    return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
            student = Student.query.get(student_id)
            if not student or not student.user_id:
                return jsonify({'success': False, 'error': 'Ученик не найден'}), 404
            user_id = student.user_id

        rows = (
            db.session.query(
                AnalyticsEvent,
                Tasks.task_number,
                Submission.assignment_id,
                Answer.assignment_task_id,
            )
            .outerjoin(Tasks, AnalyticsEvent.task_id == Tasks.task_id)
            .outerjoin(Submission, AnalyticsEvent.submission_id == Submission.submission_id)
            .outerjoin(Answer, AnalyticsEvent.answer_id == Answer.answer_id)
            .filter(AnalyticsEvent.user_id == user_id)
            .order_by(AnalyticsEvent.timestamp.desc(), AnalyticsEvent.id.desc())
            .limit(200)
            .all()
        )
        history = []
        for ev, task_number, assignment_id, assignment_task_id in rows:
            flags = ev.behavior_flags or {}
            difficulty = ev.task_difficulty
            if difficulty == 1:
                difficulty_label = 'База'
            elif difficulty == 3:
                difficulty_label = 'Хард'
            else:
                difficulty_label = 'Стандарт'

            sid = int(ev.submission_id) if ev.submission_id is not None else None
            atid = int(assignment_task_id) if assignment_task_id is not None else None
            urls = {'submission': None, 'submission_task': None, 'grade': None}
            if sid is not None:
                base = f'/submissions/{sid}'
                focus = f'?focus_at={atid}' if atid is not None else ''
                urls['submission'] = base
                urls['submission_task'] = f'{base}{focus}' if atid is not None else base
                urls['grade'] = f'{base}/grade{focus}' if atid is not None else f'{base}/grade'

            history.append({
                'event_id': ev.id,
                'timestamp': ev.timestamp.isoformat() if ev.timestamp else None,
                'task_number': int(task_number) if task_number is not None else (int(ev.task_type) if ev.task_type else None),
                'is_correct': bool(ev.is_correct),
                'mmr_delta': round(float(ev.mmr_delta or 0.0), 2),
                'old_rating': round(float(ev.old_rating or 0.0), 2) if ev.old_rating is not None else None,
                'new_rating': round(float(ev.new_rating or 0.0), 2) if ev.new_rating is not None else None,
                'difficulty_label': flags.get('difficulty_label') or difficulty_label,
                'time_spent_sec': ev.time_spent_sec,
                'time_coeff': flags.get('time_coeff'),
                'attempt_coeff': flags.get('attempt_coeff'),
                'calibration_multiplier': flags.get('calibration_multiplier'),
                'time_band': flags.get('time_band'),
                'mode': ev.mode,
                'attempt_no': ev.attempt_no,
                'submission_id': sid,
                'answer_id': int(ev.answer_id) if ev.answer_id is not None else None,
                'task_id': int(ev.task_id) if ev.task_id is not None else None,
                'assignment_id': int(assignment_id) if assignment_id is not None else None,
                'assignment_task_id': atid,
                'urls': urls,
                'rating_comment': flags.get('rating_comment'),
                'teacher_adjusted': bool(flags.get('teacher_adjusted')),
                'mmr_rating_source': 'manual' if flags.get('teacher_adjusted') else 'auto',
            })
        return jsonify({'success': True, 'history': history})
    except Exception as e:
        logger.error(f'Ошибка /api/analytics/history: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


def _internal_telegram_token_ok() -> bool:
    secret = (os.environ.get('TELEGRAM_INTERNAL_API_SECRET') or os.environ.get('BOT_INTERNAL_TOKEN') or '').strip()
    if not secret:
        logger.warning('internal telegram: no TELEGRAM_INTERNAL_API_SECRET / BOT_INTERNAL_TOKEN')
        return False
    provided = (request.headers.get('X-Internal-Token') or request.headers.get('X-Bot-Token') or '').strip()
    return secrets.compare_digest(provided, secret)


@api_bp.route('/api/internal/telegram/dispatch', methods=['POST'])
def api_internal_telegram_dispatch():
    """
    Внутренний API: поставить в очередь отправку пользователю в Telegram.
    Заголовок: X-Internal-Token (или X-Bot-Token) = BOT_INTERNAL_TOKEN или TELEGRAM_INTERNAL_API_SECRET.
    """
    if not _internal_telegram_token_ok():
        return jsonify({'success': False, 'error': 'unauthorized'}), 401
    data = request.get_json() or {}
    event = (data.get('event') or '').strip()
    payload = data.get('payload') or {}
    if event != 'send_to_user':
        return jsonify({'success': False, 'error': 'unknown_event'}), 400
    uid = payload.get('user_id')
    text = (payload.get('text') or '').strip()
    kind = (payload.get('kind') or '').strip() or None
    if uid is None or not text:
        return jsonify({'success': False, 'error': 'invalid_payload'}), 400
    try:
        from app.tasks.telegram_dispatch import telegram_notify_user_task

        telegram_notify_user_task.apply_async(
            args=[int(uid), text, kind],
            retry=False
        )
        return jsonify({'success': True, 'queued': True})
    except Exception as e:
        logger.error('api_internal_telegram_dispatch: %s', e, exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@api_bp.route('/api/bug_report', methods=['POST'])
@login_required
def api_bug_report():
    """Сохранение баг-репорта от пользователя платформы"""
    try:
        data = request.get_json() if request.is_json else request.form.to_dict()
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': 'request_body_must_be_object'}), 400
        raw_description = data.get('description')
        raw_url_context = data.get('url_context')
        description = raw_description.strip() if isinstance(raw_description, str) else ''
        url_context = sanitize_support_url_context(raw_url_context)
        category = normalize_support_category(data.get('category', 'general'))

        if not description:
            return jsonify({'success': False, 'error': 'Описание ошибки обязательно'}), 400
        if len(description) > 10_000:
            return jsonify({'success': False, 'error': 'Описание ошибки превышает допустимый размер'}), 400
        if category is None:
            return jsonify({'success': False, 'error': 'Некорректная категория обращения'}), 400

        from app.models import PlatformBugReport, UserProfile
        report = PlatformBugReport(
            user_id=current_user.id,
            category=category,
            url_context=url_context,
            description=description,
            status='new'
        )
        db.session.add(report)
        db.session.commit()

        # Уведомить TG всех создателей/главных администраторов
        try:
            creator_users = User.query.filter(User.role.in_(['creator', 'chief_admin'])).all()
            tg_text = (
                f"🐛 Новый баг-репорт #{report.id}\n"
                f"От: {current_user.username}\n"
            )
            if url_context:
                tg_text += f"Страница: {url_context[:200]}\n"
            tg_text += f"\n{description[:500]}"
            if len(description) > 500:
                tg_text += "..."

            from app.telegram.user_notify import notify_user_by_id
            for cu in creator_users:
                try:
                    notify_user_by_id(cu.id, tg_text, kind='system_errors')
                except Exception as notify_error:
                    logger.warning('Support notification delivery failed (user_id=%s error=%s)', cu.id, type(notify_error).__name__)
        except Exception as tg_err:
            logger.warning('Bug report notification preparation failed (%s)', type(tg_err).__name__)

        return jsonify({
            'success': True,
            'ticket_id': report.id,
            'message': 'Спасибо! Отчет об ошибке успешно отправлен.',
        })
    except Exception as e:
        db.session.rollback()
        logger.error('Platform support request creation failed (%s)', type(e).__name__)
        return jsonify({'success': False, 'error': 'support_request_creation_failed'}), 500


@api_bp.route('/api/bug_reports', methods=['GET'])
def api_bug_reports_list():
    """Paginated support request list behind the shared server-side permission."""
    if not current_user.is_authenticated:
        return jsonify({'success': False, 'error': 'authentication_required'}), 401
    if session.get('is_impersonating') or not has_permission(current_user, 'support.view'):
        return jsonify({'success': False, 'error': 'forbidden'}), 403
    try:
        from app.models import PlatformBugReport
        page = int(request.args.get('page', 1))
        per_page = int(request.args.get('per_page', 200))
        if page < 1 or page > 1_000_000 or per_page < 1 or per_page > 200:
            return jsonify({'success': False, 'error': 'pagination_out_of_range'}), 400
        status_filter = (request.args.get('status') or 'all').strip().lower()
        if status_filter != 'all' and status_filter not in SUPPORT_STATUSES:
            return jsonify({'success': False, 'error': 'invalid_status_filter'}), 400
        q = PlatformBugReport.query
        if status_filter != 'all':
            q = q.filter(PlatformBugReport.status == status_filter)
        pagination = q.order_by(PlatformBugReport.created_at.desc(), PlatformBugReport.id.desc()).paginate(
            page=page, per_page=per_page, error_out=False,
        )
        result = []
        for r in pagination.items:
            user_info = None
            if r.user:
                user_info = {'id': r.user.id, 'username': r.user.username}
            assignee_info = None
            if r.assignee:
                assignee_info = {'id': r.assignee.id, 'username': r.assignee.username}
            result.append({
                'id': r.id,
                'user': user_info,
                'url_context': r.url_context,
                'description': (r.description or '')[:10_000],
                'category': r.category or 'general',
                'priority': r.priority or 'normal',
                'assignee': assignee_info,
                'status': r.status,
                'created_at': r.created_at.isoformat() if r.created_at else None,
                'updated_at': r.updated_at.isoformat() if r.updated_at else None,
            })
        return jsonify({
            'success': True,
            'reports': result,
            'pagination': {
                'page': pagination.page,
                'per_page': pagination.per_page,
                'total': pagination.total,
                'pages': pagination.pages,
            },
            'timestamp_semantics': 'Existing request timestamps may be naive legacy values.',
        })
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'invalid_pagination'}), 400
    except Exception as e:
        logger.error('Support request listing failed (%s)', type(e).__name__)
        return jsonify({'success': False, 'error': 'support_request_list_failed'}), 500


@api_bp.route('/api/bug_reports/<int:report_id>/status', methods=['POST'])
def api_bug_report_set_status(report_id):
    """Change support request status with a reason and append-only audit record."""
    if not current_user.is_authenticated:
        return jsonify({'success': False, 'error': 'authentication_required'}), 401
    if session.get('is_impersonating') or not has_permission(current_user, 'support.manage'):
        return jsonify({'success': False, 'error': 'forbidden'}), 403
    try:
        from app.models import PlatformBugReport
        report = PlatformBugReport.query.get_or_404(report_id)
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            return jsonify({'success': False, 'error': 'request_body_must_be_object'}), 400
        raw_status = data.get('status')
        new_status = raw_status.strip().lower() if isinstance(raw_status, str) else None
        reason = normalize_support_reason(data.get('reason'))
        if new_status not in SUPPORT_STATUSES:
            return jsonify({'success': False, 'error': 'invalid_status'}), 400
        if not reason:
            return jsonify({'success': False, 'error': 'reason_required'}), 400
        previous_status = report.status
        if new_status != previous_status:
            if new_status not in SUPPORT_STATUS_TRANSITIONS.get(previous_status, set()):
                return jsonify({'success': False, 'error': 'invalid_status_transition'}), 409
            report.status = new_status
            from app.admin.audit import record_admin_action
            record_admin_action(
                action='support_ticket_updated', entity='PlatformBugReport', entity_id=report.id,
                reason=reason, details={'changes': {'status': {'from': previous_status, 'to': new_status}}},
            )
            db.session.commit()
        return jsonify({'success': True, 'status': new_status, 'changed': new_status != previous_status})
    except Exception as e:
        db.session.rollback()
        logger.error('Support request status update failed (%s)', type(e).__name__)
        return jsonify({'success': False, 'error': 'support_request_update_failed'}), 500


@api_bp.route('/api/v2/code/trace', methods=['POST'])
@csrf.exempt
@limiter.limit('10 per minute')
def api_code_trace():
    """Run the visual tracer only in a dedicated, networkless container."""
    if not current_user.is_authenticated:
        return jsonify({'success': False, 'error': 'authentication_required', 'frames': []}), 401
    data = request.get_json(silent=True) or {}
    code = data.get('code')
    if not isinstance(code, str) or not code.strip() or len(code.encode('utf-8')) > 24_000:
        return jsonify({'success': False, 'error': 'Код пуст или превышает допустимый размер.', 'frames': []}), 400
    try:
        max_steps = int(data.get('max_steps', 200))
    except (TypeError, ValueError):
        max_steps = 200
    from app.python_sandbox_client import PythonSandboxUnavailable, trace_python_code
    try:
        result = trace_python_code(
            code,
            data.get('file_name', 'main.py'),
            inputs=data.get('inputs') or data.get('stdin'),
            pause_on_input=bool(data.get('pause_on_input', True)),
            max_steps=max_steps,
        )
    except PythonSandboxUnavailable:
        return jsonify({'success': False, 'error': 'Безопасный исполнитель трассировки временно недоступен.', 'frames': []}), 503
    return jsonify(result)
