"""
Маршруты для управления студентами
"""
import json
import logging  # Логирование для отладки и прод-логов
import os
import re
from math import ceil
from flask import render_template, request, redirect, url_for, flash, jsonify, current_app  # current_app нужен для определения типа БД (Postgres)
from flask_login import login_required
from sqlalchemy import text, or_, func  # text нужен для выполнения SQL setval(pg_get_serial_sequence(...)) при сбитых sequences
from sqlalchemy.orm import joinedload
from sqlalchemy.exc import OperationalError, ProgrammingError
from datetime import datetime, timedelta
import csv
import io
from flask import Response

from flask_wtf.csrf import generate_csrf as csrf_token, validate_csrf, CSRFError

from app.students import students_bp
from app.students.forms import StudentForm, normalize_school_class
from app.students.utils import get_sorted_assignments
from app.students.stats_service import StatsService
from app.lessons.forms import LessonForm, ensure_introductory_without_homework
from app.lessons.lifecycle import transition_lesson_status
from app.notifications.service import notify_student_and_parents
from app.telegram.user_notify import notify_user_by_id
from app.utils.datetime_utc import effective_timezone_name
from app.utils.relationship_scope import (
    can_user_access_student,
    get_family_tie_between,
    get_family_ties_for_student,
    is_creator_or_admin,
    remove_family_ties_for_parent,
    remove_family_ties_for_student,
)
from app.utils.lesson_time import parse_local_lesson_datetime, lesson_storage_to_local
from app.models import (
    AuditLog,
    Course,
    Student,
    StudentTaskStatistics,
    StudentLearningPlanItem,
    GradebookEntry,
    Topic,
    Lesson,
    LessonTask,
    LearningTrajectory,
    TrajectoryModule,
    db,
    moscow_now,
    MOSCOW_TZ,
    TOMSK_TZ,
    Submission,
    Assignment,
    StudentCourseEnrollment,
    CallRequest,
)
from app.models import User, UserProfile, TelegramStartLead, FamilyTie, Enrollment
from app.utils.student_id_manager import assign_platform_id_if_needed
from core.audit_logger import audit_logger
from flask_login import current_user
from app.utils.db_migrations import ensure_schema_columns
from app.auth.rbac_utils import get_user_scope, has_permission
from app.utils.subscription_access import get_course_lesson_balance_summary, get_effective_access_for_user
from app.utils.achievement_service import build_student_achievement_catalog

logger = logging.getLogger(__name__)


def _absolute_app_url(path: str) -> str:
    base = (os.environ.get('APP_URL') or '').rstrip('/')
    if base:
        return f'{base}{path}'
    return path


def _normalize_tg_username(value: str | None) -> str:
    value = (value or '').strip()
    if value.startswith('https://t.me/'):
        value = value.rsplit('/', 1)[-1]
    return value.strip().lstrip('@').lower()


def _telegram_display(profile: UserProfile | None) -> str:
    if not profile:
        return ''
    if profile.telegram_id:
        return str(profile.telegram_id)
    if profile.telegram_chat_id:
        return f'chat_id {profile.telegram_chat_id}'
    return ''

def _get_student_user_for_scope(student: Student) -> User | None:
    """Сопоставляет Student с User по user_id или legacy student_id."""
    if not student:
        return None
    if getattr(student, 'user_id', None):
        u = User.query.get(student.user_id)
        if u:
            return u
    try:
        u = User.query.get(student.student_id)
        if u and u.role == 'student':
            return u
    except Exception:
        pass
    return None


def _can_access_student(student: Student) -> bool:
    """
    Унифицированная проверка доступа к ученику:
    - admin/creator: всё
    - student: только себя (user_id или legacy student_id==User.id)
    - tutor/parent: через data scope (Enrollment/FamilyTie)
    """
    if not current_user.is_authenticated:
        return False

    if current_user.is_creator() or current_user.is_admin():
        return True

    if current_user.is_student():
        if getattr(student, 'user_id', None) == current_user.id:
            return True
        if student.student_id == current_user.id:
            return True
        return False

    if getattr(student, 'mentor_id', None) == current_user.id:
        return True

    st_user = _get_student_user_for_scope(student)
    if can_user_access_student(current_user, student_user_id=getattr(st_user, 'id', None), student_platform_id=student.student_id):
        return True
    scope = get_user_scope(current_user)
    if scope.get('can_see_all'):
        return True
    return student.student_id in (scope.get('student_pk_ids') or [])


def _guard_student_access(student_id: int) -> Student:
    student = Student.query.get_or_404(student_id)
    if not _can_access_student(student):
        from flask import abort
        abort(403)
    return student


def _parse_datetime_local(value: str | None):
    """Парсим значение из input[type=datetime-local]. Храним как naive (обычно MSK)."""
    if not value:
        return None
    value = value.strip()
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except Exception:
        return None


def _delete_student_related_rows(student_id: int, linked_user_id: int | None = None) -> None:
    """Удаляет зависимые записи, которые не везде имеют DB-level cascade."""
    from app import models as m

    lesson_ids = [
        row[0]
        for row in db.session.query(Lesson.lesson_id)
        .filter(Lesson.student_id == student_id)
        .all()
    ]
    lesson_task_ids = []
    if lesson_ids:
        lesson_task_ids = [
            row[0]
            for row in db.session.query(LessonTask.lesson_task_id)
            .filter(LessonTask.lesson_id.in_(lesson_ids))
            .all()
        ]
        if lesson_task_ids:
            m.LessonTaskTeacherComment.query.filter(
                m.LessonTaskTeacherComment.lesson_task_id.in_(lesson_task_ids)
            ).delete(synchronize_session=False)
            m.LessonTaskAttempt.query.filter(
                m.LessonTaskAttempt.lesson_task_id.in_(lesson_task_ids)
            ).delete(synchronize_session=False)
        m.LessonMaterialLink.query.filter(
            m.LessonMaterialLink.lesson_id.in_(lesson_ids)
        ).delete(synchronize_session=False)
        m.LessonMessage.query.filter(
            m.LessonMessage.lesson_id.in_(lesson_ids)
        ).delete(synchronize_session=False)
        m.LessonWhiteboard.query.filter(
            m.LessonWhiteboard.lesson_id.in_(lesson_ids)
        ).delete(synchronize_session=False)
        m.PendingAssignmentNotification.query.filter(
            m.PendingAssignmentNotification.lesson_id.in_(lesson_ids)
        ).delete(synchronize_session=False)
        LessonTask.query.filter(LessonTask.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)

    submission_ids = [
        row[0]
        for row in db.session.query(Submission.submission_id)
        .filter(Submission.student_id == student_id)
        .all()
    ]
    if submission_ids:
        from core.db_models import SubmissionTelegramDeadlineSent

        m.Answer.query.filter(m.Answer.submission_id.in_(submission_ids)).delete(synchronize_session=False)
        m.SubmissionAttempt.query.filter(
            m.SubmissionAttempt.submission_id.in_(submission_ids)
        ).delete(synchronize_session=False)
        m.SubmissionComment.query.filter(
            m.SubmissionComment.submission_id.in_(submission_ids)
        ).delete(synchronize_session=False)
        m.SubmissionCommentThreadRead.query.filter(
            m.SubmissionCommentThreadRead.submission_id.in_(submission_ids)
        ).delete(synchronize_session=False)
        SubmissionTelegramDeadlineSent.query.filter(
            SubmissionTelegramDeadlineSent.submission_id.in_(submission_ids)
        ).delete(synchronize_session=False)

    course_ids = [
        row[0]
        for row in db.session.query(LearningTrajectory.course_id)
        .filter(LearningTrajectory.student_id == student_id)
        .all()
    ]
    if course_ids:
        m.TrajectoryModule.query.filter(
            m.TrajectoryModule.course_id.in_(course_ids)
        ).delete(synchronize_session=False)

    for model in (
        m.GroupStudent,
        m.StudentDiagnosticCheckpoint,
        m.StudentTaskSeen,
        m.PendingAssignmentNotification,
        m.RecurringLessonSlot,
        m.CallRequest,
        m.InviteLink,
        m.TrainerSession,
        m.TrainerLlmLog,
        m.StudentTheoryAccess,
        m.StudentTheoryState,
        m.TheoryFeedback,
        m.TheoryFeedbackHistory,
        StudentTaskStatistics,
        GradebookEntry,
        StudentLearningPlanItem,
        StudentCourseEnrollment,
        LearningTrajectory,
        Submission,
        Lesson,
        Enrollment,
    ):
        model.query.filter_by(student_id=student_id).delete(synchronize_session=False)

    if linked_user_id:
        remove_family_ties_for_student(linked_user_id)
        m.Enrollment.query.filter_by(student_id=linked_user_id).delete(synchronize_session=False)
        m.StudentWorkspaceFile.query.filter_by(user_id=linked_user_id).delete(synchronize_session=False)
        m.TaskCanvasDrawing.query.filter_by(user_id=linked_user_id).delete(synchronize_session=False)


def _delete_user_related_rows(user_id: int) -> None:
    """Удаляет/отвязывает зависимости User перед физическим удалением демо-аккаунта."""
    from app import models as m
    from core.db_models import (
        AnalyticsEvent,
        AuditLog,
        BotAdmin,
        BotErrorReport,
        MiroUserToken,
        PlatformBugReport,
        QAComment,
        QATask,
        ReferralCode,
        ReferralUsage,
        RematchQueue,
        Reminder,
        SubmissionTelegramDeadlineSent,
        TelegramStartLead,
        UserConsent,
        UserMastery,
        UserNotification,
        UserRole,
        UserSubscription,
        UserTaskMMR,
    )

    remove_family_ties_for_parent(user_id)
    remove_family_ties_for_student(user_id)
    m.Enrollment.query.filter(
        or_(m.Enrollment.student_id == user_id, m.Enrollment.tutor_id == user_id)
    ).delete(synchronize_session=False)

    qa_task_ids = [
        row[0]
        for row in db.session.query(QATask.id)
        .filter(QATask.reporter_id == user_id)
        .all()
    ]
    if qa_task_ids:
        QAComment.query.filter(QAComment.task_id.in_(qa_task_ids)).delete(synchronize_session=False)
        QATask.query.filter(QATask.id.in_(qa_task_ids)).delete(synchronize_session=False)
    QAComment.query.filter_by(author_id=user_id).delete(synchronize_session=False)
    QATask.query.filter_by(assignee_id=user_id).update(
        {'assignee_id': None},
        synchronize_session=False,
    )

    assignment_ids = [
        row[0]
        for row in db.session.query(m.Assignment.assignment_id)
        .filter(m.Assignment.created_by_id == user_id)
        .all()
    ]
    if assignment_ids:
        submission_ids = [
            row[0]
            for row in db.session.query(m.Submission.submission_id)
            .filter(m.Submission.assignment_id.in_(assignment_ids))
            .all()
        ]
        if submission_ids:
            m.Answer.query.filter(m.Answer.submission_id.in_(submission_ids)).delete(synchronize_session=False)
            m.SubmissionAttempt.query.filter(
                m.SubmissionAttempt.submission_id.in_(submission_ids)
            ).delete(synchronize_session=False)
            m.SubmissionComment.query.filter(
                m.SubmissionComment.submission_id.in_(submission_ids)
            ).delete(synchronize_session=False)
            m.SubmissionCommentThreadRead.query.filter(
                m.SubmissionCommentThreadRead.submission_id.in_(submission_ids)
            ).delete(synchronize_session=False)
            m.GradebookEntry.query.filter(
                m.GradebookEntry.submission_id.in_(submission_ids)
            ).delete(synchronize_session=False)
            SubmissionTelegramDeadlineSent.query.filter(
                SubmissionTelegramDeadlineSent.submission_id.in_(submission_ids)
            ).delete(synchronize_session=False)
        m.AssignmentTask.query.filter(
            m.AssignmentTask.assignment_id.in_(assignment_ids)
        ).delete(synchronize_session=False)
        m.Submission.query.filter(
            m.Submission.assignment_id.in_(assignment_ids)
        ).delete(synchronize_session=False)
        m.Assignment.query.filter(
            m.Assignment.assignment_id.in_(assignment_ids)
        ).delete(synchronize_session=False)

    for model in (
        UserRole,
        UserNotification,
        m.UserProfile,
        MiroUserToken,
        ReferralUsage,
        Reminder,
        BotAdmin,
        UserSubscription,
        m.TrainerSession,
        m.TrainerLlmLog,
        UserMastery,
        AnalyticsEvent,
        UserTaskMMR,
        RematchQueue,
        m.StudentWorkspaceFile,
        m.TaskCanvasDrawing,
        PlatformBugReport,
        UserConsent,
    ):
        model.query.filter_by(user_id=user_id).delete(synchronize_session=False)

    m.CallRequest.query.filter_by(created_by_user_id=user_id).delete(synchronize_session=False)

    ReferralCode.query.filter_by(creator_id=user_id).delete(synchronize_session=False)
    m.LessonMessage.query.filter_by(author_user_id=user_id).delete(synchronize_session=False)
    m.LessonTaskTeacherComment.query.filter_by(author_user_id=user_id).delete(synchronize_session=False)
    m.SubmissionComment.query.filter_by(author_id=user_id).delete(synchronize_session=False)

    m.StudentDiagnosticCheckpoint.query.filter_by(created_by_user_id=user_id).update(
        {'created_by_user_id': None},
        synchronize_session=False,
    )
    m.GroupStudent.query.filter_by(added_by_user_id=user_id).update(
        {'added_by_user_id': None},
        synchronize_session=False,
    )
    m.LearningTrajectory.query.filter_by(created_by_user_id=user_id).update(
        {'created_by_user_id': None},
        synchronize_session=False,
    )
    m.MaterialAsset.query.filter_by(owner_user_id=user_id).update(
        {'owner_user_id': None},
        synchronize_session=False,
    )
    m.LessonMaterialLink.query.filter_by(created_by_user_id=user_id).update(
        {'created_by_user_id': None},
        synchronize_session=False,
    )
    m.LessonRoomTemplate.query.filter_by(created_by_user_id=user_id).update(
        {'created_by_user_id': None},
        synchronize_session=False,
    )
    m.RecurringLessonSlot.query.filter_by(owner_user_id=user_id).update(
        {'owner_user_id': None},
        synchronize_session=False,
    )
    m.RubricTemplate.query.filter_by(owner_user_id=user_id).update(
        {'owner_user_id': None},
        synchronize_session=False,
    )
    m.GradebookEntry.query.filter_by(created_by_user_id=user_id).update(
        {'created_by_user_id': None},
        synchronize_session=False,
    )
    m.TheoryFeedback.query.filter_by(user_id=user_id).update(
        {'user_id': None},
        synchronize_session=False,
    )
    m.TheoryFeedbackHistory.query.filter_by(user_id=user_id).update(
        {'user_id': None},
        synchronize_session=False,
    )
    m.TheoryBlock.query.filter_by(author_id=user_id).update(
        {'author_id': None},
        synchronize_session=False,
    )
    m.TheoryGroup.query.filter_by(created_by=user_id).update(
        {'created_by': None},
        synchronize_session=False,
    )
    TelegramStartLead.query.filter_by(assigned_user_id=user_id).update(
        {'assigned_user_id': None},
        synchronize_session=False,
    )
    BotErrorReport.query.filter_by(user_id=user_id).update(
        {'user_id': None},
        synchronize_session=False,
    )
    BotErrorReport.query.filter_by(admin_user_id=user_id).update(
        {'admin_user_id': None},
        synchronize_session=False,
    )
    AuditLog.query.filter_by(user_id=user_id).update(
        {'user_id': None},
        synchronize_session=False,
    )

@students_bp.route('/students/list')
@login_required
def students_list():
    """V2 Route for student list rendering sandbox/students.html layout."""
    return redirect(url_for('main.dashboard', **request.args))


@students_bp.route('/student/<int:student_id>/telegram/link-request', methods=['POST'])
@login_required
def student_telegram_link_request(student_id: int):
    """Админ запрашивает у ученика подтверждение ручной привязки Telegram."""
    if not (current_user.is_admin() or current_user.is_creator()):
        from flask import abort
        abort(403)

    student = Student.query.get_or_404(student_id)
    student_user = _get_student_user_for_scope(student)
    if not student_user:
        flash('У ученика нет связанного аккаунта платформы.', 'error')
        return redirect(url_for('students.student_profile', student_id=student_id))

    tg_username = _normalize_tg_username(request.form.get('telegram_username'))
    if not tg_username:
        flash('Укажи Telegram-тег ученика, например @username.', 'error')
        return redirect(url_for('students.student_profile', student_id=student_id))

    lead = TelegramStartLead.query.filter(func.lower(TelegramStartLead.telegram_username) == tg_username).first()
    target_chat_id = getattr(lead, 'telegram_chat_id', None)
    if not target_chat_id:
        existing_profile = UserProfile.query.filter(
            func.lower(UserProfile.telegram_id).in_((tg_username, f'@{tg_username}'))
        ).filter(UserProfile.telegram_chat_id.isnot(None)).first()
        if existing_profile and existing_profile.user and existing_profile.user.is_active:
            target_chat_id = existing_profile.telegram_chat_id

    if not target_chat_id:
        flash('Не могу написать этому Telegram: ученик должен сначала открыть бота BooStudy и нажать /start.', 'error')
        return redirect(url_for('students.student_profile', student_id=student_id))

    admin_profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    admin_chat_id = getattr(admin_profile, 'telegram_chat_id', None)
    if not admin_chat_id:
        flash('Сначала привяжи Telegram к своему аккаунту, чтобы получить обратную связь о подтверждении.', 'error')
        return redirect(url_for('students.student_profile', student_id=student_id))

    student_profile = UserProfile.query.filter_by(user_id=student_user.id).first()
    if not student_profile:
        student_profile = UserProfile(user_id=student_user.id)
        db.session.add(student_profile)
        db.session.flush()

    from app.telegram.linking import create_admin_link_request, TelegramLinkInvalid
    try:
        callback, request_digest = create_admin_link_request(
            db.session, student_profile, chat_id=int(target_chat_id), admin_id=current_user.id)
    except TelegramLinkInvalid:
        db.session.rollback()
        flash('Аккаунт или права администратора изменились. Обнови страницу.', 'error')
        return redirect(url_for('students.student_profile', student_id=student_id))

    from markupsafe import escape
    admin_name = getattr(current_user, 'username', None) or 'администратор'
    msg = (
        '🔗 <b>Запрос на привязку Telegram к BooStudy</b>\n\n'
        f'Аккаунт на платформе: <b>{escape(student.name)}</b>\n'
        f'Запросил: <b>{escape(admin_name)}</b>\n\n'
        'Если это твой аккаунт BooStudy, подтверди связь кнопкой ниже.'
    )
    markup = {'inline_keyboard': [[{
        'text': '✅ Подтвердить привязку',
        'callback_data': callback,
    }]]}
    from app.telegram.delivery import enqueue_direct_delivery
    row = enqueue_direct_delivery(
        int(student_user.id),
        int(target_chat_id),
        msg,
        kind='operational_alert',
        dedupe_key=f'telegram:student-link-request:{student_profile.profile_id}:{request_digest}',
        reply_markup=markup,
    )
    if row.status in {'pending', 'processing', 'retry', 'sent'}:
        flash(f'Запрос на привязку отправлен @{tg_username}.', 'success')
    else:
        flash('Не удалось отправить запрос в Telegram. Проверь тег и что ученик писал боту.', 'error')
    return redirect(url_for('students.student_profile', student_id=student_id))


@students_bp.route('/student/<int:student_id>/telegram/unlink', methods=['POST'])
@login_required
def student_telegram_unlink(student_id: int):
    """Админская отвязка Telegram без подтверждения ученика."""
    if not (current_user.is_admin() or current_user.is_creator()):
        from flask import abort
        abort(403)

    student = Student.query.get_or_404(student_id)
    student_user = _get_student_user_for_scope(student)
    if not student_user:
        flash('У ученика нет связанного аккаунта платформы.', 'error')
        return redirect(url_for('students.student_profile', student_id=student_id))

    profile = UserProfile.query.filter_by(user_id=student_user.id).first()
    from app.telegram.linking import telegram_identity_can_revoke, unlink_telegram_identity
    if not telegram_identity_can_revoke(student_user, profile):
        flash('Telegram у ученика уже не привязан.', 'info')
        return redirect(url_for('students.student_profile', student_id=student_id))

    unlink_telegram_identity(db.session, user=student_user, profile=profile)
    student.telegram = None
    student.telegram_username = None
    db.session.commit()
    flash('Telegram отвязан от аккаунта ученика.', 'success')
    return redirect(url_for('students.student_profile', student_id=student_id))

@students_bp.route('/student/new', methods=['GET', 'POST'])
@login_required
def student_new():
    """Создание нового студента"""
    if not (current_user.is_admin() or current_user.is_creator()):
        from flask import abort
        abort(403)

    form = StudentForm()

    if form.validate_on_submit():
        try:
            platform_id = form.platform_id.data.strip() if form.platform_id.data else None
            if platform_id:
                existing_student = Student.query.filter_by(platform_id=platform_id).first()
                if existing_student:
                    flash(f'Ученик с ID "{platform_id}" уже существует! (Ученик: {existing_student.name})', 'error')
                    return redirect(url_for('students.student_new'))

            school_class_value = normalize_school_class(form.school_class.data)
            goal_text_value = form.goal_text.data.strip() if (form.goal_text.data and form.goal_text.data.strip()) else None
            programming_language_value = form.programming_language.data.strip() if (form.programming_language.data and form.programming_language.data.strip()) else None
            
            student = Student(
                name=form.name.data,
                platform_id=platform_id,
                target_score=form.target_score.data,
                deadline=form.deadline.data,
                diagnostic_level=form.diagnostic_level.data,
                preferences=form.preferences.data,
                strengths=form.strengths.data,
                weaknesses=form.weaknesses.data,
                overall_rating=form.overall_rating.data,
                description=form.description.data,
                notes=form.notes.data,
                category=form.category.data if form.category.data else None,
                school_class=school_class_value,
                goal_text=goal_text_value,
                programming_language=programming_language_value
            )
            
            if not platform_id:
                assign_platform_id_if_needed(student)
            
            db.session.add(student)
            db.session.flush()
            try:
                from app.realtime.events import emit_student_event
                emit_student_event(
                    'student.created',
                    student,
                    actor_id=getattr(current_user, 'id', None),
                )
            except Exception:
                pass
            db.session.commit()
            
            try:
                audit_logger.log(
                    action='create_student',
                    status='success',
                    metadata={
                        'name': student.name,
                        'platform_id': student.platform_id,
                        'category': student.category,
                        'school_class': student.school_class,
                        'goal_text': student.goal_text,
                        'programming_language': student.programming_language
                    }
                )
            except Exception as log_err:
                logger.warning(f"Ошибка при логировании создания ученика: {log_err}")
            
            flash(f'Ученик {student.name} успешно добавлен!', 'success')
            return redirect(url_for('main.dashboard'))
        except Exception as e:
            db.session.rollback()
            logger.error(f'Ошибка при добавлении ученика: {e}', exc_info=True)
            
            try:
                audit_logger.log_error(
                    action='create_student',
                    entity='Student',
                    error=str(e),
                    metadata={'form_data': {k: str(v) for k, v in form.data.items() if k != 'csrf_token'}}
                )
            except Exception as log_error:
                logger.error(f'Ошибка при логировании: {log_error}')
            
            flash(f'Ошибка при добавлении ученика: {str(e)}', 'error')
            return redirect(url_for('students.student_new'))

    if request.method == 'POST' and not form.validate_on_submit():
        logger.warning(f'Ошибки валидации формы при создании ученика: {form.errors}')

    return render_template('student_form.html', form=form, title='Добавить ученика', is_new=True)

import hashlib
import secrets
from datetime import timedelta
from core.db_models import InviteLink, TeacherStudent, moscow_now

def ensure_invitelinks_schema():
    """Фоновая проверка и добавление полей teacher_id, student_id, revoked_at в InviteLinks при необходимости."""
    try:
        from sqlalchemy import inspect, text
        inspector = inspect(db.engine)
        table_names = inspector.get_table_names()
        inv_table = 'InviteLinks' if 'InviteLinks' in table_names else ('invitelinks' if 'invitelinks' in table_names else None)
        if inv_table:
            cols = {c['name'] for c in inspector.get_columns(inv_table)}
            if 'teacher_id' not in cols:
                db.session.execute(text(f'ALTER TABLE "{inv_table}" ADD COLUMN teacher_id INTEGER'))
                db.session.commit()
            if 'student_id' not in cols:
                db.session.execute(text(f'ALTER TABLE "{inv_table}" ADD COLUMN student_id INTEGER'))
                db.session.commit()
            if 'revoked_at' not in cols:
                col_type = 'TIMESTAMP' if db.engine.name == 'postgresql' else 'DATETIME'
                db.session.execute(text(f'ALTER TABLE "{inv_table}" ADD COLUMN revoked_at {col_type}'))
                db.session.commit()
    except Exception:
        try:
            db.session.rollback()
        except Exception:
            pass

@students_bp.route('/api/teacher/invites/student', methods=['POST'])
@students_bp.route('/api/teacher/invites/generate', methods=['POST'])
@students_bp.route('/api/teacher/generate_invite', methods=['POST'])
@login_required
def generate_student_invite_api():
    """Генерация безопасной токен-ссылки приглашения для нового ученика"""
    if not (current_user.is_tutor() or current_user.is_admin()):
        return jsonify({'status': 'error', 'message': 'Доступ запрещён'}), 403

    ensure_invitelinks_schema()

    try:
        payload = request.get_json(silent=True) or request.form or {}
        req_subject = (payload.get('subject') or '').strip()[:120]
        if not req_subject:
            tp = getattr(current_user, 'teacher_profile', None)
            if tp and hasattr(tp, 'get_subjects_list'):
                subj_list = tp.get_subjects_list()
                if subj_list:
                    req_subject = subj_list[0][:120]
            if not req_subject and tp and getattr(tp, 'specialization', None):
                req_subject = str(tp.specialization).strip()[:120]

        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()
        expires_at = moscow_now() + timedelta(days=7)

        invite = InviteLink(
            token_hash=token_hash,
            email='',
            role='student',
            teacher_id=current_user.id,
            created_by_user_id=current_user.id,
            expires_at=expires_at,
            subject=req_subject or None,
        )
        db.session.add(invite)
        db.session.commit()

        host = request.host_url.rstrip('/')
        invite_url = f"{host}/register/student/{raw_token}"

        return jsonify({
            'status': 'success',
            'success': True,
            'token': raw_token,
            'invite_code': raw_token,
            'invite_url': invite_url,
            'subject': invite.subject or '',
            'expires_at': expires_at.strftime('%d.%m.%Y %H:%M'),
            'message': 'Ссылка-приглашение для ученика успешно создана'
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error generating student invite: {e}", exc_info=True)
        return jsonify({'status': 'error', 'message': 'Внутренняя ошибка сервера'}), 500


@students_bp.route('/api/teacher/invites/parent', methods=['POST'])
@login_required
def generate_parent_invite_api():
    """Генерация безопасной токен-ссылки приглашения для родителя конкретного ученика"""
    if not (current_user.is_tutor() or current_user.is_admin()):
        return jsonify({'status': 'error', 'message': 'Доступ запрещён'}), 403

    data = request.get_json(silent=True) or request.form or {}
    student_param = data.get('student_id')
    if not student_param:
        return jsonify({'status': 'error', 'message': 'Укажите ID ученика'}), 400

    student = Student.query.get(student_param)
    if not student:
        student = Student.query.filter_by(user_id=student_param).first()
    if not student:
        return jsonify({'status': 'error', 'message': 'Ученик не найден'}), 404

    from app.utils.relationship_scope import can_user_access_student
    if not can_user_access_student(current_user, student_user_id=student.user_id, student_platform_id=student.student_id):
        return jsonify({'status': 'error', 'message': 'У вас нет доступа к этому ученику'}), 403

    ensure_invitelinks_schema()

    try:
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()
        expires_at = moscow_now() + timedelta(days=7)

        invite = InviteLink(
            token_hash=token_hash,
            email='',
            role='parent',
            student_id=student.student_id,
            teacher_id=current_user.id,
            created_by_user_id=current_user.id,
            expires_at=expires_at
        )
        db.session.add(invite)
        db.session.commit()

        host = request.host_url.rstrip('/')
        invite_url = f"{host}/register/parent/{raw_token}"

        return jsonify({
            'status': 'success',
            'success': True,
            'token': raw_token,
            'invite_url': invite_url,
            'student_name': student.name,
            'expires_at': expires_at.strftime('%d.%m.%Y %H:%M'),
            'message': f'Ссылка-приглашение для родителя ученика {student.name} создана'
        }), 200
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error generating parent invite: {e}", exc_info=True)
        return jsonify({'status': 'error', 'message': 'Внутренняя ошибка сервера'}), 500


@students_bp.route('/api/teacher/invites/revoke', methods=['POST'])
@login_required
def revoke_invite_api():
    """Отзыв токена приглашения"""
    data = request.get_json(silent=True) or request.form or {}
    invite_id = data.get('invite_id')
    token = data.get('token')

    invite = None
    if invite_id:
        invite = InviteLink.query.get(invite_id)
    elif token:
        token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
        invite = InviteLink.query.filter_by(token_hash=token_hash).first()

    if not invite:
        return jsonify({'status': 'error', 'message': 'Приглашение не найдено'}), 404

    if invite.created_by_user_id != current_user.id and not current_user.is_admin():
        return jsonify({'status': 'error', 'message': 'Отказать в доступе'}), 403

    invite.revoke()
    db.session.commit()
    return jsonify({'status': 'success', 'success': True, 'message': 'Приглашение успешно отозвано'}), 200


@students_bp.route('/api/teacher/invites/list', methods=['GET'])
@login_required
def list_invites_api():
    """Список приглашений, созданных преподавателем"""
    if not (current_user.is_tutor() or current_user.is_admin()):
        return jsonify({'status': 'error', 'message': 'Доступ запрещён'}), 403

    invites = InviteLink.query.filter_by(created_by_user_id=current_user.id).order_by(InviteLink.created_at.desc()).limit(100).all()
    result = []
    for inv in invites:
        st_name = inv.student.name if inv.student else None
        result.append({
            'invite_id': inv.invite_id,
            'role': inv.role,
            'student_name': st_name,
            'is_valid': inv.is_valid,
            'used_at': inv.used_at.isoformat() if inv.used_at else None,
            'revoked_at': inv.revoked_at.isoformat() if inv.revoked_at else None,
            'expires_at': inv.expires_at.isoformat() if inv.expires_at else None,
            'created_at': inv.created_at.isoformat() if inv.created_at else None,
        })

    return jsonify({'status': 'success', 'invites': result}), 200


@students_bp.route('/student/<int:student_id>')
@students_bp.route('/students/<int:student_id>')
@students_bp.route('/teacher/students/<int:student_id>')
@login_required
def student_profile(student_id):
    """Профиль студента (V2 Sandbox Universal Profile)"""
    student = Student.query.get(student_id)
    if not student:
        student = Student.query.filter_by(user_id=student_id).first()
    
    if student and student.user_id:
        return redirect(url_for('main.universal_profile_view', user_id=student.user_id))
    
    if student:
        return redirect(url_for('students.teacher_student_dashboard', student_id=student.student_id))
        
    return redirect(url_for('main.universal_profile_view', user_id=student_id))


_LESSON_STATUS_LABELS_RU = {
    'completed': 'Проведён',
    'planned': 'Запланирован',
    'in_progress': 'Идёт сейчас',
    'cancelled': 'Отменён',
}


def _lesson_direction_info(lesson_obj) -> tuple[str, str]:
    from app.schedule.subject_service import format_direction_label, normalize_direction_tokens

    course_obj = getattr(lesson_obj, 'exam_course', None)
    d_exam, d_subj, d_lvl, d_name = normalize_direction_tokens(
        subject=lesson_obj.subject,
        title=course_obj.title if course_obj else None,
        slug=course_obj.slug if course_obj else None,
    )
    label = format_direction_label(
        d_exam, d_subj, d_lvl, fallback_name=(lesson_obj.subject or d_name)
    )
    return (lesson_obj.subject or d_name or 'Информатика'), label


def _build_student_lesson_history(
    student: Student,
    actor_user,
    *,
    q: str = '',
    subject: str = '',
    status: str = '',
    period: str = 'all',
    date_from: str = '',
    date_to: str = '',
    teacher_id: int | None = None,
    page: int = 1,
    per_page: int = 20,
) -> dict:
    """Build RBAC-scoped, filtered, paginated lesson history & accurate metrics for a student."""
    is_admin_actor = bool(is_creator_or_admin(actor_user))

    base_query = (
        Lesson.query.options(
            joinedload(Lesson.teacher),
            joinedload(Lesson.exam_course),
        )
        .filter(Lesson.student_id == student.student_id)
    )
    if not is_admin_actor:
        if student.mentor_id and int(student.mentor_id) == int(actor_user.id):
            base_query = base_query.filter(
                or_(Lesson.teacher_id == actor_user.id, Lesson.teacher_id.is_(None))
            )
        else:
            base_query = base_query.filter(Lesson.teacher_id == actor_user.id)

    scoped_lessons = base_query.order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).all()

    # Pre-fetch AuditLog billing metadata for all scoped lessons in one query
    scoped_ids = [int(l.lesson_id) for l in scoped_lessons]
    audit_billing_by_lid: dict[int, dict] = {}
    if scoped_ids:
        audit_rows = (
            AuditLog.query.filter(
                AuditLog.entity == 'Lesson',
                AuditLog.entity_id.in_(scoped_ids),
                AuditLog.action == 'lesson.balance_deducted',
            )
            .order_by(AuditLog.id.desc())
            .all()
        )
        for ar in audit_rows:
            if ar.entity_id and int(ar.entity_id) not in audit_billing_by_lid:
                raw_meta = ar.get_metadata() if hasattr(ar, 'get_metadata') else None
                meta = raw_meta if isinstance(raw_meta, dict) else {}
                audit_billing_by_lid[int(ar.entity_id)] = meta

    # Compute accurate unpaginated summary across scoped lessons
    completed_count = 0
    planned_count = 0
    in_progress_count = 0
    cancelled_count = 0
    total_completed_minutes = 0
    total_billed_units = 0
    by_subject_map: dict[str, dict] = {}
    teachers_map: dict[int, str] = {}
    subjects_map: dict[str, str] = {}
    first_dt = None
    last_dt = None

    for l in scoped_lessons:
        st_code = str(l.status or 'planned').strip().lower()
        dur = int(l.duration or 60)
        subj_name, dir_label = _lesson_direction_info(l)
        subjects_map.setdefault(dir_label, subj_name)

        if l.teacher_id and l.teacher:
            teachers_map.setdefault(int(l.teacher_id), l.teacher.username or f'Преподаватель #{l.teacher_id}')

        if l.lesson_date:
            if first_dt is None or l.lesson_date < first_dt:
                first_dt = l.lesson_date
            if last_dt is None or l.lesson_date > last_dt:
                last_dt = l.lesson_date

        bucket = by_subject_map.setdefault(
            dir_label,
            {'label': dir_label, 'subject': subj_name, 'total': 0, 'completed': 0, 'minutes': 0},
        )
        bucket['total'] += 1

        if st_code == 'completed':
            completed_count += 1
            total_completed_minutes += dur
            bucket['completed'] += 1
            bucket['minutes'] += dur
        elif st_code == 'planned':
            planned_count += 1
        elif st_code == 'in_progress':
            in_progress_count += 1
        elif st_code == 'cancelled':
            cancelled_count += 1

        b_meta = audit_billing_by_lid.get(int(l.lesson_id))
        if b_meta and b_meta.get('units') is not None:
            total_billed_units += int(b_meta.get('units') or 0)
        elif l.balance_deducted:
            total_billed_units += max(1, ceil(dur / 60))

    # Apply filters in Python over the preloaded scoped set (accurate & preserves direction normalization)
    q_clean = (q or '').strip().lower()
    subj_clean = (subject or '').strip().lower()
    status_clean = (status or '').strip().lower()
    period_clean = (period or 'all').strip().lower()

    now_dt = moscow_now()
    cutoff_from = None
    if period_clean == '7d':
        cutoff_from = now_dt - timedelta(days=7)
    elif period_clean == '30d':
        cutoff_from = now_dt - timedelta(days=30)
    elif period_clean == '90d':
        cutoff_from = now_dt - timedelta(days=90)

    df_dt = None
    dt_dt = None
    if date_from:
        try:
            df_dt = datetime.strptime(date_from.strip(), '%Y-%m-%d')
        except ValueError:
            df_dt = None
    if date_to:
        try:
            dt_dt = datetime.strptime(date_to.strip(), '%Y-%m-%d').replace(hour=23, minute=59, second=59)
        except ValueError:
            dt_dt = None

    filtered_lessons = []
    for l in scoped_lessons:
        st_code = str(l.status or 'planned').strip().lower()
        if status_clean and st_code != status_clean:
            continue
        if is_admin_actor and teacher_id and int(l.teacher_id or 0) != int(teacher_id):
            continue
        subj_name, dir_label = _lesson_direction_info(l)
        if subj_clean:
            if subj_clean not in subj_name.lower() and subj_clean not in dir_label.lower():
                continue
        if q_clean:
            haystack = ' '.join(
                str(part or '')
                for part in (l.lesson_id, l.topic, l.subject, dir_label, l.notes, l.homework)
            ).lower()
            if q_clean not in haystack:
                continue
        if l.lesson_date:
            l_naive = l.lesson_date.replace(tzinfo=None) if getattr(l.lesson_date, 'tzinfo', None) else l.lesson_date
            if cutoff_from and l_naive < cutoff_from:
                continue
            if df_dt and l_naive < df_dt:
                continue
            if dt_dt and l_naive > dt_dt:
                continue
        elif cutoff_from or df_dt or dt_dt:
            continue

        filtered_lessons.append((l, subj_name, dir_label))

    total_filtered = len(filtered_lessons)
    safe_per_page = max(1, min(100, int(per_page or 20)))
    safe_page = max(1, int(page or 1))
    start_idx = (safe_page - 1) * safe_per_page
    end_idx = start_idx + safe_per_page
    page_slice = filtered_lessons[start_idx:end_idx]

    items = []
    for l, subj_name, dir_label in page_slice:
        st_code = str(l.status or 'planned').strip().lower()
        dur = int(l.duration or 60)
        b_meta = audit_billing_by_lid.get(int(l.lesson_id)) or {}
        billed_units = b_meta.get('units')
        if billed_units is None and l.balance_deducted:
            billed_units = max(1, ceil(dur / 60))
        source_balance = b_meta.get('source_balance')
        t_name = l.teacher.username if l.teacher else None
        hw_text = (l.homework or '').strip()
        items.append({
            'lesson_id': int(l.lesson_id),
            'topic': (l.topic or '').strip() or 'Занятие',
            'subject': subj_name,
            'direction_label': dir_label,
            'status': st_code,
            'status_label': _LESSON_STATUS_LABELS_RU.get(st_code, st_code),
            'lesson_date_iso': l.lesson_date.isoformat() if l.lesson_date else None,
            'date_label': l.lesson_date.strftime('%d.%m.%Y') if l.lesson_date else '—',
            'time_label': l.lesson_date.strftime('%H:%M') if l.lesson_date else '',
            'duration': dur,
            'lesson_type': l.lesson_type or 'regular',
            'balance_deducted': bool(l.balance_deducted),
            'billed_units': int(billed_units) if billed_units is not None else None,
            'source_balance': source_balance,
            'teacher_id': int(l.teacher_id) if l.teacher_id else None,
            'teacher_name': t_name,
            'homework_preview': (hw_text[:110] + '…') if len(hw_text) > 110 else hw_text,
            'notes_preview': ((l.notes or '').strip()[:110] + '…') if len((l.notes or '').strip()) > 110 else (l.notes or '').strip(),
            'room_url': url_for('lessons.lesson_interactive_room', lesson_id=l.lesson_id),
            'is_completed': st_code == 'completed',
            'is_cancelled': st_code == 'cancelled',
        })

    return {
        'items': items,
        'summary': {
            'total_count': len(scoped_lessons),
            'filtered_count': total_filtered,
            'completed_count': completed_count,
            'planned_count': planned_count,
            'in_progress_count': in_progress_count,
            'cancelled_count': cancelled_count,
            'total_completed_minutes': total_completed_minutes,
            'total_completed_hours': round(total_completed_minutes / 60, 1),
            'total_billed_units': total_billed_units,
            'first_lesson_date': first_dt.strftime('%d.%m.%Y') if first_dt else None,
            'last_lesson_date': last_dt.strftime('%d.%m.%Y') if last_dt else None,
            'by_subject': sorted(by_subject_map.values(), key=lambda x: (-x['total'], x['label'])),
        },
        'filters': {
            'available_subjects': sorted(subjects_map.keys()),
            'available_teachers': [
                {'id': tid, 'name': tname} for tid, tname in sorted(teachers_map.items(), key=lambda x: x[1])
            ] if is_admin_actor else [],
            'can_filter_teacher': is_admin_actor,
        },
        'pagination': {
            'page': safe_page,
            'per_page': safe_per_page,
            'total': total_filtered,
            'has_more': end_idx < total_filtered,
        },
    }


@students_bp.route('/api/students/<int:student_id>/lessons-history', methods=['GET'])
@login_required
def api_student_lessons_history(student_id: int):
    """JSON API for searching, filtering, and paginating a student's lesson history."""
    if not (current_user.is_admin() or current_user.is_creator() or current_user.is_tutor() or current_user.role in ('teacher', 'tutor')):
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403

    student = _guard_student_access(student_id)
    payload = _build_student_lesson_history(
        student,
        current_user,
        q=request.args.get('q', ''),
        subject=request.args.get('subject', ''),
        status=request.args.get('status', ''),
        period=request.args.get('period', 'all'),
        date_from=request.args.get('date_from', ''),
        date_to=request.args.get('date_to', ''),
        teacher_id=request.args.get('teacher_id', type=int),
        page=request.args.get('page', default=1, type=int),
        per_page=request.args.get('per_page', default=20, type=int),
    )
    return jsonify({'success': True, **payload}), 200


@students_bp.route('/student/<int:student_id>/dashboard')
@students_bp.route('/students/<int:student_id>/dashboard')
@login_required
def teacher_student_dashboard(student_id: int):
    """Дашборд ученика со стороны преподавателя/создателя."""
    student = _guard_student_access(student_id)
    student_user = _get_student_user_for_scope(student)
    course_balance_summary = {
        'courses': [], 'total_lessons': 0, 'has_active_subscriptions': False,
    }
    if student_user:
        try:
            course_balance_summary = get_course_lesson_balance_summary(student_user.id)
        except Exception:
            db.session.rollback()
            from flask import current_app
            current_app.logger.exception('Unable to load course lesson balances for student %s', student_user.id)
            course_balance_summary['load_error'] = True
    
    now = moscow_now()
    active_lesson = Lesson.query.filter_by(student_id=student.student_id, status='in_progress').order_by(Lesson.lesson_date.desc()).first()
    upcoming_lesson = (
        Lesson.query
        .filter(Lesson.student_id == student.student_id, Lesson.status == 'planned', Lesson.lesson_date >= now)
        .order_by(Lesson.lesson_date.asc())
        .first()
    )

    lesson_history = _build_student_lesson_history(student, current_user, page=1, per_page=20)
    recent_lessons = Lesson.query.filter_by(student_id=student.student_id).order_by(Lesson.lesson_date.desc()).limit(10).all()
    recent_submissions = Submission.query.filter_by(student_id=student.student_id).order_by(Submission.submitted_at.desc()).limit(10).all()

    family_ties = FamilyTie.query.filter_by(student_id=student_user.id).all() if student_user else []
    parents_count = len(family_ties)

    tutor_user = User.query.get(student.tutor_id) if getattr(student, 'tutor_id', None) else None
    student_profile_obj = UserProfile.query.filter_by(user_id=student_user.id).first() if student_user else None

    return render_template(
        'sandbox/teacher_dashboard.html',
        student=student,
        user=student_user,
        course_balance_summary=course_balance_summary,
        student_profile=student_profile_obj,
        active_lesson=active_lesson,
        upcoming_lesson=upcoming_lesson,
        recent_lessons=recent_lessons,
        lesson_history=lesson_history,
        recent_submissions=recent_submissions,
        parents_count=parents_count,
        tutor_user=tutor_user,
        active_page='student_dashboard'
    )


@students_bp.route('/student/<int:student_id>/balance', methods=['POST'])
@login_required
def student_update_balance(student_id: int):
    """Обновление баланса оплаченных уроков ученика из дашборда преподавателя."""
    if not (current_user.is_admin() or current_user.is_creator() or current_user.is_tutor() or current_user.role in ('teacher', 'tutor')):
        from flask import abort
        abort(403)

    student = _guard_student_access(student_id)
    try:
        new_balance = int(request.form.get('lessons_balance', 0))
        old_balance = student.lessons_balance or 0
        student.lessons_balance = new_balance
        delta = new_balance - old_balance
        if delta != 0:
            from app.billing.balance_ledger import record_balance_transaction
            tx_reason = (request.form.get('balance_reason') or '').strip() or (
                'Пополнение баланса преподавателем' if delta > 0 else 'Корректировка баланса преподавателем'
            )
            record_balance_transaction(
                student.student_id,
                delta=delta,
                balance_after=new_balance,
                reason=tx_reason,
                kind='topup' if delta > 0 else 'manual_adjust',
                actor_user_id=current_user.id,
            )
        db.session.commit()

        try:
            from app.realtime.events import emit_balance_updated
            emit_balance_updated(
                student,
                before=old_balance,
                after=new_balance,
                reason='manual_update',
                actor_id=current_user.id,
                source_balance='student_manual',
                defer_to_commit=False,
            )
        except Exception:
            pass

        # Отправляем уведомление ученику при смене баланса
        if student.user_id:
            from app.telegram.notifications import notify_lesson_balance_changed
            notify_lesson_balance_changed(
                student_user_id=student.user_id,
                before=old_balance,
                after=new_balance,
                reason='Обновление преподавателем',
                source='manual'
            )
        flash(f'Баланс уроков ученика {student.name} успешно обновлен до {new_balance}!', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error(f"Error updating student balance: {e}", exc_info=True)
        flash(f'Ошибка при обновлении баланса: {e}', 'error')

    return redirect(url_for('students.teacher_student_dashboard', student_id=student_id))


@students_bp.route('/student/<int:student_id>/xp', methods=['POST'])
@login_required
def student_update_xp(student_id: int):
    """
    Редактирование опыта и начисление поощрительных очков ученику.
    Доступно создателю, администраторам и преподавателям/тьюторам.
    
    Поддерживает:
      - mode='set': явная установка нового значения опыта (например, 5000 XP)
      - mode='bonus' / 'award': начисление поощрительных очков (+delta_xp)
    """
    is_staff = (
        current_user.is_admin()
        or current_user.is_creator()
        or current_user.is_tutor()
        or current_user.role in ('admin', 'creator', 'teacher', 'tutor')
    )
    if not is_staff:
        if request.is_json:
            return jsonify({'success': False, 'error': 'Доступ запрещён. Требуются права создателя или администратора.'}), 403
        abort(403)

    student = _guard_student_access(student_id)
    payload = request.get_json(silent=True) if request.is_json else request.form

    mode = str(payload.get('mode') or payload.get('action') or '').strip().lower()
    reason = str(payload.get('reason') or '').strip()

    # Извлечение численного значения
    raw_val = payload.get('amount')
    if raw_val is None:
        raw_val = payload.get('bonus_xp')
        if raw_val is not None and not mode:
            mode = 'bonus'
    if raw_val is None:
        raw_val = payload.get('xp') or payload.get('set_xp') or payload.get('new_xp')
        if raw_val is not None and not mode:
            mode = 'set'

    if not mode:
        mode = 'bonus' if 'bonus' in payload else 'set'

    try:
        val = int(raw_val or 0)
    except (ValueError, TypeError):
        if request.is_json:
            return jsonify({'success': False, 'error': 'Некорректное значение опыта'}), 400
        flash('Некорректное числовое значение опыта', 'error')
        return redirect(request.referrer or url_for('students.teacher_student_dashboard', student_id=student_id))

    from app.utils.xp_service import calculate_level_from_xp
    from app.utils.achievement_service import check_and_grant_dynamic_achievements

    old_xp = int(student.xp or 0)
    old_level = int(student.level or 1)

    try:
        if mode in ('set', 'replace', 'exact'):
            new_xp = max(0, val)
            student.xp = new_xp
        else:
            # Режим поощрительных очков (бонус)
            new_xp = max(0, old_xp + val)
            student.xp = new_xp

        new_level = calculate_level_from_xp(student.xp)
        student.level = new_level

        check_and_grant_dynamic_achievements(student, commit=False)
        db.session.commit()

        # Аудит
        audit_logger.log(
            action='adjust_student_xp',
            entity='Student',
            entity_id=student.student_id,
            status='success',
            metadata={
                'mode': mode,
                'old_xp': old_xp,
                'new_xp': student.xp,
                'old_level': old_level,
                'new_level': student.level,
                'delta': student.xp - old_xp,
                'reason': reason or None,
                'actor_user_id': current_user.id
            }
        )

        # Оповещение ученика через Telegram/уведомления при начислении поощрения
        if student.user_id and (student.xp != old_xp):
            try:
                from app.telegram.notifications import notify_user
                delta = student.xp - old_xp
                if delta > 0:
                    note_body = f"Вам начислено +{delta} XP поощрительных очков! Текущий уровень: {new_level} ({student.xp} XP)."
                    if reason:
                        note_body += f"\nПричина: {reason}"
                    notify_user(student.user_id, kind='xp_awarded', title='🎉 Поощрительный опыт!', body=note_body)
            except Exception as notif_err:
                logger.debug("Failed to send XP notification: %s", notif_err)

        if request.is_json:
            return jsonify({
                'success': True,
                'status': 'ok',
                'student_id': student.student_id,
                'old_xp': old_xp,
                'xp': student.xp,
                'level': student.level,
                'delta': student.xp - old_xp,
                'mode': mode,
                'reason': reason,
                'message': f'Опыт ученика успешно обновлён: {student.xp} XP'
            })

        delta_str = f"+{student.xp - old_xp}" if (student.xp - old_xp) > 0 else str(student.xp - old_xp)
        flash(f'Опыт ученика {student.name} успешно обновлён: {student.xp} XP ({delta_str} XP, Уровень {student.level})!', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error("Error updating student XP: %s", e, exc_info=True)
        if request.is_json:
            return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
        flash(f'Ошибка при обновлении опыта: {e}', 'error')

    return redirect(request.referrer or url_for('students.teacher_student_dashboard', student_id=student_id))


@students_bp.route('/student/<int:student_id>/streak', methods=['POST'])
@login_required
def student_update_streak_admin(student_id: int):
    """
    Редактирование серии активности (стрика) и переключение заморозки ученика.
    Доступно создателю, администраторам и преподавателям/тьюторам.
    """
    is_staff = (
        current_user.is_admin()
        or current_user.is_creator()
        or current_user.is_tutor()
        or current_user.role in ('admin', 'creator', 'teacher', 'tutor')
    )
    if not is_staff:
        if request.is_json:
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        abort(403)

    student = _guard_student_access(student_id)
    payload = request.get_json(silent=True) if request.is_json else request.form

    from app.utils.streak_service import pluralize_days

    old_streak = int(student.streak_days or 0)
    old_frozen = bool(getattr(student, 'streak_frozen', False))

    action = payload.get('action')
    streak_days_raw = payload.get('streak_days') if 'streak_days' in payload else payload.get('days')
    frozen_raw = payload.get('streak_frozen') if 'streak_frozen' in payload else payload.get('frozen')
    streak_weeks_raw = payload.get('streak_weeks') if 'streak_weeks' in payload else payload.get('weeks')
    weeks_frozen_raw = payload.get('streak_weeks_frozen') if 'streak_weeks_frozen' in payload else payload.get('weeks_frozen')

    old_weeks = int(student.streak_weeks or 0)
    old_weeks_frozen = bool(getattr(student, 'streak_weeks_frozen', False))

    from app.utils.streak_service import pluralize_days, pluralize_weeks

    try:
        if action == 'reset':
            student.streak_days = 0
            student.streak_frozen = False
            student.last_activity_date = None
            student.streak_weeks = 0
            student.streak_weeks_frozen = False
            student.last_completed_week = None
        else:
            if streak_days_raw is not None:
                new_days = max(0, int(streak_days_raw))
                student.streak_days = new_days
                if new_days > 0:
                    student.last_activity_date = moscow_now().date()

            if frozen_raw is not None:
                if isinstance(frozen_raw, str):
                    student.streak_frozen = frozen_raw.lower() in ('1', 'true', 'yes', 'on')
                else:
                    student.streak_frozen = bool(frozen_raw)

            if streak_weeks_raw is not None:
                student.streak_weeks = max(0, int(streak_weeks_raw))

            if weeks_frozen_raw is not None:
                if isinstance(weeks_frozen_raw, str):
                    student.streak_weeks_frozen = weeks_frozen_raw.lower() in ('1', 'true', 'yes', 'on')
                else:
                    student.streak_weeks_frozen = bool(weeks_frozen_raw)

        from app.utils.achievement_service import check_and_grant_dynamic_achievements
        check_and_grant_dynamic_achievements(student, commit=False)

        db.session.commit()

        audit_logger.log(
            action='adjust_student_streak',
            entity='Student',
            entity_id=student.student_id,
            status='success',
            metadata={
                'old_streak': old_streak,
                'new_streak': student.streak_days,
                'old_frozen': old_frozen,
                'new_frozen': student.streak_frozen,
                'old_weeks': old_weeks,
                'new_weeks': student.streak_weeks,
                'actor_user_id': current_user.id
            }
        )

        if request.is_json:
            return jsonify({
                'success': True,
                'status': 'ok',
                'student_id': student.student_id,
                'streak_days': student.streak_days,
                'streak_frozen': student.streak_frozen,
                'days_label': pluralize_days(student.streak_days),
                'label': pluralize_days(student.streak_days),
                'streak_weeks': student.streak_weeks,
                'streak_weeks_frozen': getattr(student, 'streak_weeks_frozen', False),
                'weeks_label': pluralize_weeks(student.streak_weeks),
                'message': 'Стрик успешно сохранен'
            })

        flash(f'Серия ученика {student.name} обновлена: {pluralize_days(student.streak_days)} (Заморозка: {"ВКЛ" if student.streak_frozen else "ВЫКЛ"})!', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error("Error updating student streak: %s", e, exc_info=True)
        if request.is_json:
            return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
        flash(f'Ошибка при обновлении серии: {e}', 'error')

    return redirect(request.referrer or url_for('students.teacher_student_dashboard', student_id=student_id))


@students_bp.route('/student/<int:student_id>/study_time', methods=['POST'])
@login_required
def student_update_study_time_admin(student_id: int):
    """
    Редактирование учебного времени ученика со стороны преподавателя/администратора/создателя.
    Поддерживает:
      - mode='add': добавить минуты или часы к общему времени (например, +60 мин за очное занятие)
      - mode='set': установить точное значение времени (в минутах или часах)
    """
    is_staff = (
        current_user.is_admin()
        or current_user.is_creator()
        or current_user.is_tutor()
        or current_user.role in ('admin', 'creator', 'teacher', 'tutor')
    )
    if not is_staff:
        if request.is_json:
            return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
        abort(403)

    student = _guard_student_access(student_id)
    payload = request.get_json(silent=True) if request.is_json else request.form

    mode = str(payload.get('mode') or 'add').strip().lower()
    minutes = payload.get('minutes')
    hours = payload.get('hours')
    seconds = payload.get('seconds')

    delta_sec = 0
    if seconds is not None:
        try:
            delta_sec += int(seconds)
        except (ValueError, TypeError):
            pass
    if minutes is not None:
        try:
            delta_sec += int(minutes) * 60
        except (ValueError, TypeError):
            pass
    if hours is not None:
        try:
            delta_sec += int(hours) * 3600
        except (ValueError, TypeError):
            pass

    old_sec = int(student.study_time_seconds or 0)
    try:
        if mode in ('set', 'exact', 'replace'):
            new_sec = max(0, delta_sec)
        else:
            new_sec = max(0, old_sec + delta_sec)

        student.study_time_seconds = new_sec

        if new_sec >= 3600:
            from app.utils.achievement_service import process_achievement_event
            process_achievement_event(student, 'secret_marathon_hour', commit=False)

        db.session.commit()

        audit_logger.log(
            action='adjust_student_study_time',
            entity='Student',
            entity_id=student.student_id,
            status='success',
            metadata={
                'old_seconds': old_sec,
                'new_seconds': new_sec,
                'mode': mode,
                'actor_user_id': current_user.id
            }
        )

        h = new_sec // 3600
        m = (new_sec % 3600) // 60
        if h > 0:
            display_str = f"{h} ч {m:02d} мин" if m > 0 else f"{h} ч"
        elif m > 0:
            display_str = f"{m} мин"
        else:
            display_str = "0 мин"

        if request.is_json:
            return jsonify({
                'success': True,
                'status': 'ok',
                'student_id': student.student_id,
                'study_time_seconds': new_sec,
                'total_seconds': new_sec,
                'display': display_str,
                'study_time_display': display_str,
                'message': f'Учебное время успешно обновлено: {display_str}'
            })

        flash(f'Учебное время ученика {student.name} обновлено: {display_str}', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error("Error updating student study time: %s", e, exc_info=True)
        if request.is_json:
            return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500
        flash(f'Ошибка: {e}', 'error')

    return redirect(request.referrer or url_for('students.teacher_student_dashboard', student_id=student_id))



@students_bp.route('/student/<int:student_id>/chat')
@login_required
def student_chat(student_id: int):
    """Retired web chat kept as a compatible redirect to the V2 student dashboard."""
    student = _guard_student_access(student_id)
    return redirect(url_for('students.teacher_student_dashboard', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/call-request', methods=['GET', 'POST'])
@login_required
def student_call_request(student_id: int):
    """Заявка ученика на созвон/консультацию."""
    student = _guard_student_access(student_id)

    if request.method == 'POST':
        try:
            validate_csrf(request.form.get('csrf_token') or request.headers.get('X-CSRFToken'))
        except CSRFError:
            flash('Ошибка безопасности. Обновите страницу и попробуйте снова.', 'error')
            return redirect(url_for('students.student_call_request', student_id=student.student_id))

        preferred_at = _parse_datetime_local(request.form.get('preferred_at'))
        message = (request.form.get('message') or '').strip()
        if len(message) > 4000:
            message = message[:4000]

        try:
            req_row = CallRequest(
                student_id=student.student_id,
                created_by_user_id=current_user.id,
                preferred_at=preferred_at,
                message=message or None,
                status='new',
            )
            db.session.add(req_row)
            db.session.commit()
            mentor_id = getattr(student, 'mentor_id', None) or getattr(student, 'tutor_id', None) or getattr(student, 'teacher_id', None)
            if mentor_id and int(mentor_id) != int(current_user.id):
                try:
                    from app.notifications.service import notify_user
                    sender_role = 'parent' if current_user.is_parent() else 'student'
                    sender_role_label = 'Родитель' if sender_role == 'parent' else 'Ученик'
                    sender_name = (getattr(current_user, 'full_name', None) or getattr(current_user, 'username', None) or sender_role_label).strip()
                    student_name = (getattr(student, 'name', None) or f'Ученик #{student.student_id}').strip()
                    body_lines = [f'{sender_role_label}: {sender_name}', f'Ученик: {student_name}']
                    if preferred_at:
                        body_lines.append(f"Желаемое время: {preferred_at.strftime('%d.%m.%Y %H:%M')}")
                    if message:
                        body_lines.append(message)
                    notify_user(
                        int(mentor_id),
                        kind='parent_contact_request',
                        title=f'Запрос на созвон ({sender_role_label}: {sender_name})',
                        body='\n'.join(body_lines),
                        link_url=f'/requests?highlight=call_{req_row.id}',
                        meta={
                            'student_id': student.student_id,
                            'student_name': student_name,
                            'call_request_id': req_row.id,
                            'topic': 'Запрос на созвон',
                            'sender_name': sender_name,
                            'sender_role': sender_role,
                            'sender_role_label': sender_role_label,
                            'message': message,
                            'preferred_at': preferred_at.isoformat() if preferred_at else None,
                            'actor_user_id': current_user.id,
                            'actor_role': sender_role,
                        },
                    )
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                    logger.warning("CallRequest notification failed", exc_info=True)
            flash('Заявка отправлена. Наставник увидит её и предложит время.', 'success')
        except Exception as e:
            db.session.rollback()
            logger.error("CallRequest create failed: %s", e, exc_info=True)
            flash('Не удалось отправить заявку. Попробуйте позже.', 'error')

        return redirect(url_for('students.student_call_request', student_id=student.student_id))

    recent = []
    try:
        recent = (
            CallRequest.query
            .filter_by(student_id=student.student_id)
            .order_by(CallRequest.created_at.desc(), CallRequest.id.desc())
            .limit(10)
            .all()
        )
    except Exception:
        recent = []

    student_user_obj = User.query.get(student.user_id) if getattr(student, 'user_id', None) else None
    return render_template('student_call_request.html', student=student, student_user=student_user_obj, recent_requests=recent, active_page='student_profile')


@students_bp.route('/student/<int:student_id>/info')
@login_required
def student_info(student_id: int):
    """Профиль ученика (карточка): данные, контакты, подписка, родители. Без уроков и ленты."""
    student = Student.query.options(db.joinedload(Student.user)).get_or_404(student_id)
    if not _can_access_student(student):
        from flask import abort
        abort(403)
    if current_user.is_student():
        me_student = Student.query.filter_by(user_id=current_user.id).first()
        if not me_student:
            cand = Student.query.get(current_user.id)
            if cand and getattr(cand, 'user_id', None) is None:
                me_student = cand
        if me_student and me_student.student_id != student_id:
            return redirect(url_for('students.student_info', student_id=me_student.student_id))
    student_user_obj = User.query.get(student.user_id) if getattr(student, 'user_id', None) else None
    student_profile_obj = UserProfile.query.filter_by(user_id=student_user_obj.id).first() if student_user_obj else None
    student_subscription = None
    course_balance_summary = {
        'courses': [], 'total_lessons': 0, 'has_active_subscriptions': False,
    }
    try:
        if student_user_obj:
            student_subscription = get_effective_access_for_user(student_user_obj.id)
            course_balance_summary = get_course_lesson_balance_summary(student_user_obj.id)
    except Exception:
        db.session.rollback()
        from flask import current_app
        current_app.logger.exception('Unable to load subscription balance for student profile %s', student.student_id)
        student_subscription = None
        course_balance_summary['load_error'] = True
    parents_info = []
    try:
        can_see_parents = (
            getattr(current_user, 'is_tutor', None) and current_user.is_tutor()
        ) or (
            getattr(current_user, 'is_admin', None) and current_user.is_admin()
        ) or (
            getattr(current_user, 'is_creator', None) and current_user.is_creator()
        )
        if can_see_parents and student_user_obj:
            family_ties = get_family_ties_for_student(student_user_obj.id, include_pending=False)
            for tie in family_ties:
                try:
                    parent_user = User.query.get(tie.parent_id)
                    if parent_user:
                        parent_profile = UserProfile.query.filter_by(user_id=parent_user.id).first()
                        if parent_profile:
                            name = f"{parent_profile.first_name or ''} {parent_profile.last_name or ''}".strip()
                            if not name:
                                name = parent_user.username
                            parents_info.append({
                                'name': name,
                                'phone': parent_profile.phone,
                                'telegram_id': parent_profile.telegram_id,
                            })
                except Exception:
                    continue
    except Exception:
        pass
    tutors_list = []
    if student_user_obj:
        try:
            enrollments = Enrollment.query.filter_by(student_id=student_user_obj.id).options(
                db.joinedload(Enrollment.tutor)
            ).all()
            tutors_list = [e.tutor for e in enrollments if getattr(e, 'tutor', None)]
        except Exception:
            pass
    activity_since = moscow_now() - timedelta(days=30)
    activity_summary = {
        'completed_lessons': Lesson.query.filter(
            Lesson.student_id == student.student_id,
            Lesson.status == 'completed',
            Lesson.lesson_date >= activity_since,
        ).count(),
        'submitted_works': Submission.query.filter(
            Submission.student_id == student.student_id,
            Submission.submitted_at.isnot(None),
            Submission.submitted_at >= activity_since,
        ).count(),
        'graded_works': Submission.query.filter(
            Submission.student_id == student.student_id,
            Submission.status == 'GRADED',
            Submission.graded_at.isnot(None),
            Submission.graded_at >= activity_since,
        ).count(),
    }
    return render_template(
        'student_info.html',
        student=student,
        student_user=student_user_obj,
        student_profile=student_profile_obj,
        student_subscription=student_subscription,
        course_balance_summary=course_balance_summary,
        tutors_list=tutors_list,
        parents_info=parents_info,
        activity_summary=activity_summary,
    )


@students_bp.route('/student/<int:student_id>/plan')
@login_required
def student_learning_plan(student_id: int):
    """Учебный план/траектория ученика (просмотр для ученика/родителя, редактирование для преподавателя)."""
    student = _guard_student_access(student_id)
    if current_user.is_parent():
        from app.utils.relationship_scope import parent_can_access_area
        if not (student.user_id and parent_can_access_area(current_user.id, student.user_id, 'learning')):
            from flask import abort
            abort(403)
    elif not (current_user.is_student() or current_user.is_tutor() or current_user.is_admin() or current_user.is_creator() or has_permission(current_user, 'diagnostics.view')):
        from flask import abort
        abort(403)

    is_teacher_actor = (not current_user.is_student()) and (not current_user.is_parent())
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    can_edit = is_teacher_actor and (has_permission(current_user, 'plan.edit') or is_tutor_actor)

    items = StudentLearningPlanItem.query.filter_by(student_id=student.student_id).order_by(
        StudentLearningPlanItem.priority.desc(),
        StudentLearningPlanItem.due_date.asc(),
        StudentLearningPlanItem.item_id.desc(),
    ).all()

    topics = []
    modules = []
    if can_edit:
        topics = Topic.query.order_by(Topic.name.asc()).all()
        modules = (
            TrajectoryModule.query.join(LearningTrajectory, TrajectoryModule.course_id == LearningTrajectory.course_id)
            .filter(LearningTrajectory.student_id == student.student_id)
            .order_by(TrajectoryModule.order_index.asc(), TrajectoryModule.module_id.asc())
            .all()
        )

    status_counts = {'planned': 0, 'in_progress': 0, 'done': 0, 'failed': 0}
    for it in items:
        key = (it.status or 'planned').strip().lower()
        if key not in status_counts:
            key = 'planned'
        status_counts[key] += 1

    return render_template(
        'student_learning_plan.html',
        student=student,
        items=items,
        topics=topics,
        modules=modules,
        can_edit=can_edit,
        status_counts=status_counts,
    )


@students_bp.route('/student/<int:student_id>/plan/items/create', methods=['POST'])
@login_required
def student_learning_plan_item_create(student_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'plan.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)

    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название пункта траектории обязательно.', 'danger')
        return redirect(url_for('students.student_learning_plan', student_id=student.student_id))

    status = (request.form.get('status') or 'planned').strip().lower()
    if status not in {'planned', 'in_progress', 'done', 'failed'}:
        status = 'planned'

    due_date = _parse_datetime_local(request.form.get('due_date'))
    priority = request.form.get('priority', type=int) or 0
    notes = (request.form.get('notes') or '').strip() or None
    topic_id = request.form.get('topic_id', type=int)
    course_module_id = request.form.get('course_module_id', type=int)

    parent_id = request.form.get('parent_id', type=int)
    item = StudentLearningPlanItem(
        student_id=student.student_id,
        title=title,
        status=status,
        due_date=due_date,
        priority=priority,
        notes=notes,
        topic_id=topic_id or None,
        course_module_id=course_module_id or None,
        created_by_user_id=current_user.id,
        parent_id=parent_id or None,
    )
    db.session.add(item)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='plan_item_create', entity='StudentLearningPlanItem', error=str(e))
        flash('Не удалось добавить пункт траектории.', 'danger')
        return redirect(url_for('students.student_learning_plan', student_id=student.student_id))

    try:
        audit_logger.log(
            action='plan_item_create',
            entity='StudentLearningPlanItem',
            entity_id=item.item_id,
            status='success',
            metadata={
                'student_id': student.student_id,
                'title': item.title,
                'status': item.status,
                'due_date': item.due_date.isoformat() if item.due_date else None,
                'priority': item.priority,
            },
        )
    except Exception:
        pass
    flash('Пункт траектории добавлен.', 'success')
    return redirect(url_for('students.student_learning_plan', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/plan/items/<int:item_id>/update', methods=['POST'])
@login_required
def student_learning_plan_item_update(student_id: int, item_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'plan.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)

    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()

    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название пункта траектории обязательно.', 'danger')
        return redirect(url_for('students.student_learning_plan', student_id=student.student_id))

    status = (request.form.get('status') or 'planned').strip().lower()
    if status not in {'planned', 'in_progress', 'done', 'failed'}:
        status = 'planned'

    item.title = title
    item.status = status
    item.due_date = _parse_datetime_local(request.form.get('due_date'))
    item.priority = request.form.get('priority', type=int) or 0
    item.notes = (request.form.get('notes') or '').strip() or None
    item.topic_id = request.form.get('topic_id', type=int) or None
    item.course_module_id = request.form.get('course_module_id', type=int) or None
    item.parent_id = request.form.get('parent_id', type=int) or None

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='plan_item_update', entity='StudentLearningPlanItem', entity_id=item.item_id, error=str(e))
        flash('Не удалось обновить пункт траектории.', 'danger')
        return redirect(url_for('students.student_learning_plan', student_id=student.student_id))

    try:
        audit_logger.log(
            action='plan_item_update',
            entity='StudentLearningPlanItem',
            entity_id=item.item_id,
            status='success',
            metadata={
                'student_id': student.student_id,
                'title': item.title,
                'status': item.status,
                'due_date': item.due_date.isoformat() if item.due_date else None,
                'priority': item.priority,
            },
        )
    except Exception:
        pass
    flash('Пункт траектории обновлён.', 'success')
    return redirect(url_for('students.student_learning_plan', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/plan/items/<int:item_id>/delete', methods=['POST'])
@login_required
def student_learning_plan_item_delete(student_id: int, item_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'plan.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)

    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    meta = {'student_id': student.student_id, 'title': item.title, 'status': item.status}
    db.session.delete(item)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='plan_item_delete', entity='StudentLearningPlanItem', entity_id=item_id, error=str(e))
        flash('Не удалось удалить пункт траектории.', 'danger')
        return redirect(url_for('students.student_learning_plan', student_id=student.student_id))

    try:
        audit_logger.log(
            action='plan_item_delete',
            entity='StudentLearningPlanItem',
            entity_id=item_id,
            status='success',
            metadata=meta,
        )
    except Exception:
        pass
    flash('Пункт траектории удалён.', 'success')
    return redirect(url_for('students.student_learning_plan', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/plan/items/<int:item_id>/coords', methods=['POST'])
@login_required
def student_learning_plan_item_coords(student_id: int, item_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'plan.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)
        
    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    data = request.get_json() or {}
    item.x = data.get('x')
    item.y = data.get('y')
    try:
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@students_bp.route('/student/<int:student_id>/plan/items/<int:item_id>/parent', methods=['POST'])
@login_required
def student_learning_plan_item_parent(student_id: int, item_id: int):
    """AJAX endpoint: save parent_id for map edge connections."""
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'plan.edit') or is_tutor_actor)):
        return jsonify({'success': False, 'error': 'forbidden'}), 403

    item = StudentLearningPlanItem.query.filter_by(item_id=item_id, student_id=student.student_id).first_or_404()
    data = request.get_json() or {}
    raw_parent = data.get('parent_id')
    if raw_parent is None or raw_parent == '' or raw_parent == 0:
        item.parent_id = None
    else:
        try:
            pid = int(raw_parent)
            # Validate parent belongs to same student
            parent_item = StudentLearningPlanItem.query.filter_by(item_id=pid, student_id=student.student_id).first()
            item.parent_id = parent_item.item_id if parent_item else None
        except (ValueError, TypeError):
            item.parent_id = None
    try:
        db.session.commit()
        return jsonify({'success': True})
    except Exception as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@students_bp.route('/student/<int:student_id>/gradebook')
@login_required
def student_gradebook(student_id: int):
    """Единый журнал оценок: ученик/родитель смотрят, преподаватель редактирует."""
    student = _guard_student_access(student_id)
    if current_user.is_parent():
        from app.utils.relationship_scope import parent_can_access_area
        if not (student.user_id and parent_can_access_area(current_user.id, student.user_id, 'learning')):
            from flask import abort
            abort(403)
    if not has_permission(current_user, 'gradebook.view'):
        from flask import abort
        abort(403)

    is_teacher_actor = (not current_user.is_student()) and (not current_user.is_parent())
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    can_edit = is_teacher_actor and (has_permission(current_user, 'gradebook.edit') or is_tutor_actor)

    entries = (
        GradebookEntry.query
        .outerjoin(Submission, GradebookEntry.submission_id == Submission.submission_id)
        .outerjoin(Assignment, Submission.assignment_id == Assignment.assignment_id)
        .filter(
            GradebookEntry.student_id == student.student_id,
            db.or_(
                GradebookEntry.submission_id.is_(None),  # ручные записи
                Assignment.is_active == True,  # noqa: E712  скрываем архивные
            )
        )
        .order_by(GradebookEntry.created_at.desc(), GradebookEntry.entry_id.desc())
        .all()
    )

    lessons = []
    submissions = []
    if can_edit:
        lessons = Lesson.query.filter_by(student_id=student.student_id).order_by(Lesson.lesson_date.desc()).all()
        submissions = (
            Submission.query
            .join(Assignment, Submission.assignment_id == Assignment.assignment_id)
            .filter(
                Submission.student_id == student.student_id,
                Assignment.is_active == True,  # noqa: E712  не показываем архивные
            )
            .options(db.contains_eager(Submission.assignment))
            .order_by(Submission.assigned_at.desc())
            .all()
        )

    return render_template(
        'student_gradebook.html',
        student=student,
        entries=entries,
        can_edit=can_edit,
        lessons=lessons,
        submissions=submissions,
    )


@students_bp.route('/student/<int:student_id>/gradebook/create', methods=['POST'])
@login_required
def student_gradebook_create(student_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'gradebook.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)

    kind = (request.form.get('kind') or 'manual').strip().lower()
    if kind not in {'manual', 'lesson', 'assignment'}:
        kind = 'manual'

    title = (request.form.get('title') or '').strip()
    category = (request.form.get('category') or '').strip().lower() or None
    comment = (request.form.get('comment') or '').strip() or None
    score = request.form.get('score', type=int)
    max_score = request.form.get('max_score', type=int)
    grade_text = (request.form.get('grade_text') or '').strip() or None
    weight = request.form.get('weight', type=int) or 1

    lesson_id = request.form.get('lesson_id', type=int) if kind == 'lesson' else None
    submission_id = request.form.get('submission_id', type=int) if kind == 'assignment' else None

    if not title:
        if kind == 'lesson' and lesson_id:
            l = Lesson.query.filter_by(lesson_id=lesson_id, student_id=student.student_id).first()
            title = (l.topic or 'Урок') if l else 'Урок'
        elif kind == 'assignment' and submission_id:
            s = Submission.query.filter_by(submission_id=submission_id, student_id=student.student_id).first()
            title = (s.assignment.title if (s and s.assignment) else 'Работа') if s else 'Работа'

    if not title:
        flash('Название записи обязательно.', 'danger')
        return redirect(url_for('students.student_gradebook', student_id=student.student_id))

    entry = GradebookEntry(
        student_id=student.student_id,
        kind=kind,
        category=category,
        title=title,
        comment=comment,
        score=score,
        max_score=max_score,
        grade_text=grade_text,
        weight=weight,
        lesson_id=lesson_id,
        submission_id=submission_id,
        created_by_user_id=current_user.id,
    )
    db.session.add(entry)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='gradebook_create', entity='GradebookEntry', error=str(e))
        flash('Не удалось добавить запись в журнал.', 'danger')
        return redirect(url_for('students.student_gradebook', student_id=student.student_id))

    if student.user_id:
        try:
            from app.telegram.notifications import notify_new_gradebook_entry
            parts = []
            if entry.score is not None:
                parts.append(f'Баллы: {entry.score}' + (f' / {entry.max_score}' if entry.max_score else ''))
            if entry.grade_text:
                parts.append(str(entry.grade_text))
            score_line = ' · '.join(parts) if parts else ''
            notify_new_gradebook_entry(
                student_user_id=int(student.user_id),
                student_id=int(student.student_id),
                entry_title=entry.title or 'Запись',
                score_text=score_line,
            )
        except Exception:
            logger.warning('notify_new_gradebook_entry after gradebook_create failed', exc_info=True)

    try:
        audit_logger.log(
            action='gradebook_create',
            entity='GradebookEntry',
            entity_id=entry.entry_id,
            status='success',
            metadata={
                'student_id': student.student_id,
                'kind': entry.kind,
                'category': entry.category,
                'title': entry.title,
                'score': entry.score,
                'max_score': entry.max_score,
                'grade_text': entry.grade_text,
                'weight': entry.weight,
                'lesson_id': entry.lesson_id,
                'submission_id': entry.submission_id,
            },
        )
    except Exception:
        pass
    flash('Запись добавлена.', 'success')
    return redirect(url_for('students.student_gradebook', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/gradebook/<int:entry_id>/update', methods=['POST'])
@login_required
def student_gradebook_update(student_id: int, entry_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'gradebook.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)

    entry = GradebookEntry.query.filter_by(entry_id=entry_id, student_id=student.student_id).first_or_404()

    title = (request.form.get('title') or '').strip()
    if not title:
        flash('Название записи обязательно.', 'danger')
        return redirect(url_for('students.student_gradebook', student_id=student.student_id))

    entry.title = title
    entry.category = (request.form.get('category') or '').strip().lower() or None
    entry.comment = (request.form.get('comment') or '').strip() or None
    entry.score = request.form.get('score', type=int)
    entry.max_score = request.form.get('max_score', type=int)
    entry.grade_text = (request.form.get('grade_text') or '').strip() or None
    entry.weight = request.form.get('weight', type=int) or 1

    if (entry.kind or '').lower() == 'lesson':
        lesson_id = request.form.get('lesson_id', type=int)
        if lesson_id:
            l = Lesson.query.filter_by(lesson_id=lesson_id, student_id=student.student_id).first()
            entry.lesson_id = l.lesson_id if l else None
        else:
            entry.lesson_id = None
    if (entry.kind or '').lower() == 'assignment':
        submission_id = request.form.get('submission_id', type=int)
        if submission_id:
            s = Submission.query.filter_by(submission_id=submission_id, student_id=student.student_id).first()
            entry.submission_id = s.submission_id if s else None
        else:
            entry.submission_id = None

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='gradebook_update', entity='GradebookEntry', entity_id=entry.entry_id, error=str(e))
        flash('Не удалось обновить запись в журнале.', 'danger')
        return redirect(url_for('students.student_gradebook', student_id=student.student_id))

    try:
        audit_logger.log(
            action='gradebook_update',
            entity='GradebookEntry',
            entity_id=entry.entry_id,
            status='success',
            metadata={
                'student_id': student.student_id,
                'kind': entry.kind,
                'category': entry.category,
                'title': entry.title,
                'score': entry.score,
                'max_score': entry.max_score,
                'grade_text': entry.grade_text,
                'weight': entry.weight,
                'lesson_id': entry.lesson_id,
                'submission_id': entry.submission_id,
            },
        )
    except Exception:
        pass
    flash('Запись обновлена.', 'success')
    return redirect(url_for('students.student_gradebook', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/gradebook/<int:entry_id>/delete', methods=['POST'])
@login_required
def student_gradebook_delete(student_id: int, entry_id: int):
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'gradebook.edit') or is_tutor_actor)):
        from flask import abort
        abort(403)

    entry = GradebookEntry.query.filter_by(entry_id=entry_id, student_id=student.student_id).first_or_404()
    meta = {
        'student_id': student.student_id,
        'kind': entry.kind,
        'category': entry.category,
        'title': entry.title,
        'score': entry.score,
        'max_score': entry.max_score,
        'grade_text': entry.grade_text,
        'weight': entry.weight,
        'lesson_id': entry.lesson_id,
        'submission_id': entry.submission_id,
    }
    db.session.delete(entry)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='gradebook_delete', entity='GradebookEntry', entity_id=entry_id, error=str(e))
        flash('Не удалось удалить запись из журнала.', 'danger')
        return redirect(url_for('students.student_gradebook', student_id=student.student_id))

    try:
        audit_logger.log(
            action='gradebook_delete',
            entity='GradebookEntry',
            entity_id=entry_id,
            status='success',
            metadata=meta,
        )
    except Exception:
        pass
    flash('Запись удалена.', 'success')
    return redirect(url_for('students.student_gradebook', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/gradebook.csv')
@login_required
def student_gradebook_export_csv(student_id: int):
    """Экспорт журнала ученика в CSV."""
    student = _guard_student_access(student_id)
    if not has_permission(current_user, 'gradebook.view'):
        from flask import abort
        abort(403)

    entries = GradebookEntry.query.filter_by(student_id=student.student_id).order_by(
        GradebookEntry.created_at.asc(),
        GradebookEntry.entry_id.asc(),
    ).all()

    try:
        audit_logger.log(
            action='export_gradebook_csv',
            entity='Student',
            entity_id=student.student_id,
            status='success',
            metadata={'entries_count': len(entries)},
        )
    except Exception:
        pass

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['created_at', 'kind', 'category', 'title', 'score', 'max_score', 'grade_text', 'weight', 'comment'])
    for e in entries:
        w.writerow([
            e.created_at.isoformat() if e.created_at else '',
            e.kind or '',
            e.category or '',
            e.title or '',
            '' if e.score is None else e.score,
            '' if e.max_score is None else e.max_score,
            e.grade_text or '',
            e.weight if e.weight is not None else '',
            (e.comment or '').replace('\r', '').replace('\n', ' ').strip(),
        ])

    csv_bytes = buf.getvalue().encode('utf-8-sig')
    filename = f'gradebook-student-{student.student_id}.csv'
    return Response(
        csv_bytes,
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )


@students_bp.route('/student/<int:student_id>/gradebook.pdf')
@login_required
def student_gradebook_export_pdf(student_id: int):
    """Экспорт журнала ученика в PDF (через Playwright)."""
    student = _guard_student_access(student_id)
    if not has_permission(current_user, 'gradebook.view'):
        from flask import abort
        abort(403)

    entries = GradebookEntry.query.filter_by(student_id=student.student_id).order_by(
        GradebookEntry.created_at.asc(),
        GradebookEntry.entry_id.asc(),
    ).all()

    html = render_template('student_gradebook_print.html', student=student, entries=entries)
    filename = f'gradebook-student-{student.student_id}.pdf'

    try:
        from app.utils.pdf_export import html_to_pdf_bytes
        pdf_bytes = html_to_pdf_bytes(html)
    except Exception as e:
        logger.warning(f"PDF export not available, fallback to HTML: {e}")
        return Response(
            html,
            mimetype='text/html; charset=utf-8',
            headers={'Content-Disposition': f'inline; filename="{filename}.html"'}
        )

    try:
        audit_logger.log(
            action='export_gradebook_pdf',
            entity='Student',
            entity_id=student.student_id,
            status='success',
            metadata={'entries_count': len(entries)},
        )
    except Exception:
        pass

    return Response(
        pdf_bytes,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )


@students_bp.route('/student/<int:student_id>/diagnostics')
@login_required
def student_diagnostics(student_id: int):
    """Диагностика ученика: слабые темы + сохранённые контрольные точки."""
    student = _guard_student_access(student_id)
    if current_user.is_parent():
        from app.utils.relationship_scope import parent_can_access_area
        if not (student.user_id and parent_can_access_area(current_user.id, student.user_id, 'learning')):
            from flask import abort
            abort(403)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if not (has_permission(current_user, 'diagnostics.view') or is_tutor_actor):
        from flask import abort
        abort(403)

    from app.students.stats_service import StatsService
    from app.models import StudentDiagnosticCheckpoint

    diag_course_id = request.args.get('course_id', type=int)
    if not diag_course_id:
        enrollment = StudentCourseEnrollment.query.filter_by(student_id=student.student_id, is_active=True).first()
        if enrollment:
            diag_course_id = enrollment.course_id

    stats = None
    metrics = {}
    problem_topics = []
    problem_tasks = []
    coverage = {'scored_items': 0, 'scored_with_topics': 0, 'unique_topics': 0}
    try:
        stats = StatsService(student.student_id, course_id=diag_course_id)
        metrics = stats.get_summary_metrics()
        problem_topics = stats.get_problem_topics(threshold=60)
        try:
            problem_tasks = stats.get_problem_task_numbers(threshold=60, min_attempts=3, course_id=diag_course_id)
        except Exception:
            problem_tasks = []

        try:
            total = 0
            with_topics = 0
            uniq_topics = set()
            for _is_correct, _ratio, _weight, topics in stats._iter_scored_items():
                total += 1
                if topics:
                    with_topics += 1
                    for t in topics:
                        try:
                            name = getattr(t, 'name', None) or (t.get('name') if isinstance(t, dict) else None)
                        except Exception:
                            name = None
                        if name:
                            uniq_topics.add(str(name))
            coverage = {'scored_items': int(total), 'scored_with_topics': int(with_topics), 'unique_topics': int(len(uniq_topics))}
        except Exception:
            coverage = {'scored_items': 0, 'scored_with_topics': 0, 'unique_topics': 0}
    except Exception as e:
        logger.warning(f"Failed to compute diagnostics for student {student.student_id}: {e}")
        metrics = {}
        problem_topics = []
        problem_tasks = []
        coverage = {'scored_items': 0, 'scored_with_topics': 0, 'unique_topics': 0}

    checkpoints = []
    try:
        checkpoints = StudentDiagnosticCheckpoint.query.filter_by(student_id=student.student_id).order_by(
            StudentDiagnosticCheckpoint.created_at.desc(),
            StudentDiagnosticCheckpoint.checkpoint_id.desc(),
        ).limit(50).all()
    except Exception:
        checkpoints = []

    can_save = (not current_user.is_student()) and (not current_user.is_parent()) and (has_permission(current_user, 'diagnostics.checkpoints') or is_tutor_actor)

    recommendations = []
    try:
        for t in problem_topics[:3]:
            recommendations.append({
                'topic': getattr(t, 'name', None) or (t.get('name') if isinstance(t, dict) else None),
                'plan': '2 урока по теме + 10 задач (с разбором ошибок)',
            })
    except Exception:
        recommendations = []

    return render_template(
        'student_diagnostics.html',
        student=student,
        metrics=metrics,
        problem_topics=problem_topics,
        problem_tasks=problem_tasks,
        coverage=coverage,
        recommendations=recommendations,
        checkpoints=checkpoints,
        can_save=can_save,
    )


@students_bp.route('/student/<int:student_id>/diagnostics/checkpoints/create', methods=['POST'])
@login_required
def student_diagnostics_checkpoint_create(student_id: int):
    """Сохранить контрольную точку диагностики (учитель/админ)."""
    student = _guard_student_access(student_id)
    is_tutor_actor = bool(getattr(current_user, 'is_tutor', None) and current_user.is_tutor())
    if current_user.is_student() or current_user.is_parent() or (not (has_permission(current_user, 'diagnostics.checkpoints') or is_tutor_actor)):
        from flask import abort
        abort(403)

    from app.students.stats_service import StatsService
    from app.models import StudentDiagnosticCheckpoint

    kind = (request.form.get('kind') or 'checkpoint').strip().lower()
    if kind not in {'baseline', 'checkpoint'}:
        kind = 'checkpoint'
    note = (request.form.get('note') or '').strip() or None

    metrics = None
    problem_topics = None
    recommendations = None
    try:
        stats = StatsService(student.student_id)
        metrics = stats.get_summary_metrics()
        problem_topics = stats.get_problem_topics(threshold=60)[:10]
        recs = []
        for t in problem_topics[:3]:
            name = getattr(t, 'name', None) or (t.get('name') if isinstance(t, dict) else None)
            if name:
                recs.append({'topic': name, 'plan': '2 урока по теме + 10 задач (с разбором ошибок)'})
        recommendations = recs
    except Exception as e:
        logger.warning(f"Failed to compute diagnostics snapshot for student {student.student_id}: {e}")

    cp = StudentDiagnosticCheckpoint(
        student_id=student.student_id,
        created_by_user_id=current_user.id,
        kind=kind,
        note=note,
        metrics=metrics,
        problem_topics=problem_topics,
        recommendations=recommendations,
    )
    db.session.add(cp)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='diagnostics_checkpoint_create', entity='StudentDiagnosticCheckpoint', error=str(e))
        flash('Не удалось сохранить контрольную точку.', 'danger')
        return redirect(url_for('students.student_diagnostics', student_id=student.student_id))

    try:
        audit_logger.log(action='diagnostics_checkpoint_create', entity='StudentDiagnosticCheckpoint', entity_id=cp.checkpoint_id, status='success', metadata={'student_id': student.student_id, 'kind': kind})
    except Exception:
        pass

    flash('Контрольная точка сохранена.', 'success')
    return redirect(url_for('students.student_diagnostics', student_id=student.student_id))


@students_bp.route('/student/<int:student_id>/statistics')
@login_required
def student_statistics(student_id):
    """Совместимый URL: статистика доступна только на каноничном V2-экране."""
    return redirect(url_for('students.student_analytics', student_id=student_id))

@students_bp.route('/student/<int:student_id>/statistics/update', methods=['POST'])
@login_required
def update_statistics(student_id):
    """API endpoint для обновления ручной статистики с поддержкой разных режимов редактирования"""
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    
    try:
        logger.info(f"Получен запрос на обновление статистики для ученика {student_id}")
        
        student = Student.query.get_or_404(student_id)
        if not _can_access_student(student):
            return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403
        data = request.get_json()
        
        logger.info(f"Данные запроса: {data}")
        
        if not data or 'task_number' not in data:
            logger.warning("Не указан номер задания в запросе")
            return jsonify({'success': False, 'error': 'Не указан номер задания'}), 400
        
        task_number = int(data['task_number'])
        edit_mode = data.get('mode', 'add').lower()
        stat_course_id = data.get('course_id', type=int) if hasattr(data, 'get') else None
        try:
            stat_course_id = int(data.get('course_id')) if data.get('course_id') else None
        except (TypeError, ValueError):
            stat_course_id = None
        
        if edit_mode not in ['add', 'set', 'subtract']:
            return jsonify({'success': False, 'error': 'Некорректный режим редактирования. Используйте: add, set или subtract'}), 400
        
        manual_correct_value = int(data.get('manual_correct', 0))
        manual_incorrect_value = int(data.get('manual_incorrect', 0))
        
        if edit_mode in ['add', 'subtract']:
            if manual_correct_value < 0 or manual_incorrect_value < 0:
                return jsonify({'success': False, 'error': 'Значения должны быть неотрицательными'}), 400
        
        stat_filter = {'student_id': student_id, 'task_number': task_number}
        if stat_course_id:
            stat_filter['course_id'] = stat_course_id
        stat = StudentTaskStatistics.query.filter_by(**stat_filter).first()
        
        old_correct = stat.manual_correct if stat else 0
        old_incorrect = stat.manual_incorrect if stat else 0
        
        if stat:
            if edit_mode == 'add':
                stat.manual_correct += manual_correct_value
                stat.manual_incorrect += manual_incorrect_value
            elif edit_mode == 'set':
                stat.manual_correct = manual_correct_value
                stat.manual_incorrect = manual_incorrect_value
            elif edit_mode == 'subtract':
                stat.manual_correct = max(0, stat.manual_correct - manual_correct_value)
                stat.manual_incorrect = max(0, stat.manual_incorrect - manual_incorrect_value)
            
            stat.updated_at = moscow_now()
            logger.info(f"Обновлена запись (режим {edit_mode}): task_number={task_number}, было: correct={old_correct}, incorrect={old_incorrect}, стало: correct={stat.manual_correct}, incorrect={stat.manual_incorrect}")
        else:
            if edit_mode == 'set':
                stat = StudentTaskStatistics(
                    student_id=student_id,
                    task_number=task_number,
                    course_id=stat_course_id,
                    manual_correct=manual_correct_value,
                    manual_incorrect=manual_incorrect_value
                )
            else:  # add или subtract
                stat = StudentTaskStatistics(
                    student_id=student_id,
                    task_number=task_number,
                    course_id=stat_course_id,
                    manual_correct=max(0, manual_correct_value if edit_mode == 'add' else -manual_correct_value),
                    manual_incorrect=max(0, manual_incorrect_value if edit_mode == 'add' else -manual_incorrect_value)
                )
            db.session.add(stat)
            logger.info(f"Создана новая запись (режим {edit_mode}): task_number={task_number}, correct={stat.manual_correct}, incorrect={stat.manual_incorrect}")
        
        db.session.commit()
        
        db.session.refresh(stat)
        
        logger.info(f"Статистика успешно обновлена: student_id={student_id}, task_number={task_number}, режим={edit_mode}")
        
        try:
            audit_logger.log(
                action='update_statistics',
                entity='StudentTaskStatistics',
                entity_id=stat.stat_id,
                status='success',
                metadata={
                    'student_id': student_id,
                    'student_name': student.name,
                    'task_number': task_number,
                    'edit_mode': edit_mode,
                    'manual_correct_old': old_correct,
                    'manual_incorrect_old': old_incorrect,
                    'manual_correct_new': stat.manual_correct,
                    'manual_incorrect_new': stat.manual_incorrect
                }
            )
        except Exception as log_err:
            logger.warning(f"Ошибка при логировании: {log_err}")
        
        response_data = {
            'success': True,
            'message': 'Статистика обновлена',
            'stat_id': stat.stat_id,
            'manual_correct': stat.manual_correct,
            'manual_incorrect': stat.manual_incorrect
        }
        
        logger.info(f"Отправка ответа: {response_data}")
        return jsonify(response_data), 200
        
    except ValueError as e:
        db.session.rollback()
        return jsonify({'success': False, 'error': f'Некорректные данные: {str(e)}'}), 400
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при обновлении статистики: {e}', exc_info=True)
        audit_logger.log_error(
            action='update_statistics',
            entity='StudentTaskStatistics',
            error=str(e)
        )
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500

@students_bp.route('/student/<int:student_id>/statistics/reset', methods=['POST'])
@login_required
def reset_statistics(student_id):
    """API endpoint для сброса ручных изменений статистики"""
    if current_user.is_student() or current_user.is_parent():
        return jsonify({'success': False, 'error': 'Доступ запрещен'}), 403
    
    try:
        student = Student.query.get_or_404(student_id)
        if not _can_access_student(student):
            return jsonify({'success': False, 'error': 'Доступ к ученику запрещён'}), 403
        data = request.get_json()
        
        task_number = data.get('task_number')
        
        if task_number:
            stat = StudentTaskStatistics.query.filter_by(
                student_id=student_id,
                task_number=task_number
            ).first()
            
            if stat:
                db.session.delete(stat)
                db.session.commit()
                logger.info(f"Сброшена статистика для задания {task_number} ученика {student_id}")
                return jsonify({'success': True, 'message': 'Статистика сброшена'}), 200
            else:
                return jsonify({'success': False, 'error': 'Запись не найдена'}), 404
        else:
            stats = StudentTaskStatistics.query.filter_by(student_id=student_id).all()
            count = len(stats)
            for stat in stats:
                db.session.delete(stat)
            db.session.commit()
            logger.info(f"Сброшена вся статистика для ученика {student_id} ({count} записей)")
            return jsonify({'success': True, 'message': f'Сброшено {count} записей статистики'}), 200
        
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при сбросе статистики: {e}', exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


KEGE_TASKS_CANONICAL = {
    1: {"title": "Графы. Поиск путей", "node_code": "GRAPH-BASICS", "subtopics": ["Поиск по степеням вершин", "Весовые матрицы и симметрия"]},
    2: {"title": "Таблицы истинности", "node_code": "LOGIC-TRUTH", "subtopics": ["Построение таблицы истинности", "Анализ фрагмента с пропусками"]},
    3: {"title": "Базы данных (Excel/SQL)", "node_code": "DB-SEARCH", "subtopics": ["Связанные таблицы БД", "Многокритериальная фильтрация"]},
    4: {"title": "Кодирование (Фано)", "node_code": "INFO-ENCODING", "subtopics": ["Прямое условие Фано", "Оптимальное кодовое дерево"]},
    5: {"title": "Алгоритмы для исполнителей", "node_code": "ALG-EXEC", "subtopics": ["Поразрядные операции и двоичная запись", "Автоматы с десятичными числами"]},
    6: {"title": "Циклы и Черепаха", "node_code": "ALG-LOOPS", "subtopics": ["Геометрия на плоскости (Черепаха)", "Подсчёт целочисленных точек"]},
    7: {"title": "Кодирование изображений/звука", "node_code": "INFO-MEDIA", "subtopics": ["Кодирование растровых изображений", "Кодирование стерео/моно звука"]},
    8: {"title": "Комбинаторика (слова)", "node_code": "COMBINATORICS", "subtopics": ["Слова с ограничениями", "Числа в системах счисления"]},
    9: {"title": "Электронные таблицы (сложные условия)", "node_code": "EXCEL-COND", "subtopics": ["Условное форматирование строк", "Повторяющиеся и уникальные числа"]},
    10: {"title": "Поиск в тексте (Word)", "node_code": "TEXT-SEARCH", "subtopics": ["Поиск с учётом регистра и словоформ", "Контекстный поиск в документах"]},
    11: {"title": "Количество информации (пароли)", "node_code": "INFO-AMOUNT", "subtopics": ["Идентификационные коды и биты", "Дополнительные сведения и пароли"]},
    12: {"title": "Алгоритмы для исполнителей (строки)", "node_code": "ALG-STRINGS", "subtopics": ["Редактор строк (замена подстрок)", "Периодические последовательности"]},
    13: {"title": "IP-адресация и маски", "node_code": "NET-IP", "subtopics": ["Адресация и маски подсетей", "Количество допустимых узлов в сети"]},
    14: {"title": "Системы счисления", "node_code": "NUM-SYSTEMS", "subtopics": ["Уравнения в позиционных системах", "Анализ арифметических выражений"]},
    15: {"title": "Алгебра логики (преобразования)", "node_code": "LOGIC-ADV", "subtopics": ["Отрезки на числовой прямой", "Поразрядная конъюнкция и делители"]},
    16: {"title": "Рекурсия", "node_code": "ALG-RECURSION", "subtopics": ["Глубокая рекурсия и стек", "Мемоизация и динамика"]},
    17: {"title": "Обработка последовательностей", "node_code": "ALG-SEQ", "subtopics": ["Пары и тройки элементов", "Остатки от деления и условия кратности"]},
    18: {"title": "Динамическое программирование (робот)", "node_code": "DP-GRID", "subtopics": ["Робот в лабиринте со стенами", "Динамическое накопление монет"]},
    19: {"title": "Теория игр (1 ход)", "node_code": "GAME-THEORY-1", "subtopics": ["Одна куча камней (1 ход)", "Две кучи камней (1 ход)"]},
    20: {"title": "Теория игр (2 хода)", "node_code": "GAME-THEORY-2", "subtopics": ["Стратегия выигрыша за 2 хода", "Дерево исходов игры"]},
    21: {"title": "Теория игр (анализ)", "node_code": "GAME-THEORY-3", "subtopics": ["Гарантированный выигрыш или поражение", "Обобщенный минимакс"]},
    22: {"title": "Многопоточность (Excel/Python)", "node_code": "PARALLEL-PROC", "subtopics": ["Параллельные процессы и зависимости", "Критический путь диаграммы"]},
    23: {"title": "Динамическое программирование (кол-во путей)", "node_code": "DP-COUNT", "subtopics": ["Количество программ с обязательным этапом", "Траектории с избегаемыми числами"]},
    24: {"title": "Обработка символьных строк", "node_code": "STRINGS-HARD", "subtopics": ["Максимальная длина однородной цепочки", "Регулярные выражения и паттерны"]},
    25: {"title": "Теория чисел (делители/маски)", "node_code": "NUM-THEORY", "subtopics": ["Маски чисел (fnmatch)", "Поиск делителей с условиями"]},
    26: {"title": "Сортировка и жадные алгоритмы", "node_code": "ALG-GREEDY", "subtopics": ["Жадная упаковка и сортировка", "Интервальное планирование мероприятий"]},
    27: {"title": "Анализ данных (эффективные алгоритмы)", "node_code": "ALG-OPTIMIZATION", "subtopics": ["Кластеризация точек (A и B)", "Кольцевой буфер и префиксные суммы"]}
}

NODE_CODE_TO_KEGE_TASK = {canon['node_code']: tn for tn, canon in KEGE_TASKS_CANONICAL.items()}

SECTION_DEFINITIONS = [
    {
        'id': 'python',
        'title': 'Программирование на Python',
        'description': 'Базовые и сложные алгоритмы, обработка данных, динамика',
        'tasks': [2, 5, 8, 12, 14, 15, 16, 17, 24, 25, 26, 27],
        'weight': 60,
        'color': '#4F46E5',
        'icon': 'ph-code'
    },
    {
        'id': 'tables',
        'title': 'Электронные таблицы и БД',
        'description': 'Excel/LibreOffice, фильтры, формулы, поиск по реляционным БД',
        'tasks': [3, 9, 18, 22],
        'weight': 15,
        'color': '#059669',
        'icon': 'ph-table'
    },
    {
        'id': 'logic',
        'title': 'Логика, теория и формулы',
        'description': 'Графы, Фано, комбинаторика, теория игр, кодирование и сети',
        'tasks': [1, 4, 7, 10, 11, 13, 19, 20, 21, 23],
        'weight': 25,
        'color': '#D97706',
        'icon': 'ph-tree-structure'
    }
]

FIPI_SCALE_INFORMATICS_2025 = [
    {"primary": 0, "test": 0}, {"primary": 1, "test": 7}, {"primary": 2, "test": 14},
    {"primary": 3, "test": 20}, {"primary": 4, "test": 27}, {"primary": 5, "test": 34},
    {"primary": 6, "test": 40}, {"primary": 7, "test": 43}, {"primary": 8, "test": 46},
    {"primary": 9, "test": 48}, {"primary": 10, "test": 51}, {"primary": 11, "test": 54},
    {"primary": 12, "test": 56}, {"primary": 13, "test": 59}, {"primary": 14, "test": 62},
    {"primary": 15, "test": 64}, {"primary": 16, "test": 67}, {"primary": 17, "test": 70},
    {"primary": 18, "test": 73}, {"primary": 19, "test": 75}, {"primary": 20, "test": 78},
    {"primary": 21, "test": 80}, {"primary": 22, "test": 83}, {"primary": 23, "test": 85},
    {"primary": 24, "test": 88}, {"primary": 25, "test": 90}, {"primary": 26, "test": 93},
    {"primary": 27, "test": 95}, {"primary": 28, "test": 98}, {"primary": 29, "test": 100}
]

def resolve_task_number_from_node(node_code, node_name=""):
    if not node_code and not node_name:
        return None
    code_upper = str(node_code or '').strip().upper()
    if code_upper in NODE_CODE_TO_KEGE_TASK:
        return NODE_CODE_TO_KEGE_TASK[code_upper]
    digits = re.findall(r'\d+', code_upper)
    if digits:
        val = int(digits[0])
        if 1 <= val <= 27:
            return val
        if val == 1921:
            return 19
    if node_name:
        match = re.search(r'№\s*(\d+)', node_name)
        if match:
            val = int(match.group(1))
            if 1 <= val <= 27:
                return val
    return None


@students_bp.route('/student/<int:student_id>/analytics')
@login_required
def student_analytics(student_id):
    """Единая страница статистики и аналитики ученика с табами"""
    from app.auth.rbac_utils import get_user_scope
    
    try:
        student = Student.query.get_or_404(student_id)
    except Exception as e:
        logger.error(f"Error loading student {student_id}: {e}", exc_info=True)
        flash('Ошибка при загрузке данных ученика', 'danger')
        return redirect(url_for('main.dashboard'))

    if current_user.is_parent():
        from app.utils.relationship_scope import parent_can_access_area
        if not (student.user_id and parent_can_access_area(current_user.id, student.user_id, 'learning')):
            from flask import abort
            abort(403)

    try:
        scope = get_user_scope(current_user)
        if not scope['can_see_all']:
            student_user_id = getattr(student, 'user_id', None)
            if student_user_id is not None:
                if student_user_id not in scope['student_ids']:
                    flash('У вас нет доступа к статистике этого ученика.', 'danger')
                    return redirect(url_for('main.dashboard'))
            elif not scope['student_ids']:
                flash('У вас нет доступа к статистике этого ученика.', 'danger')
                return redirect(url_for('main.dashboard'))
    except Exception as e:
        logger.error(f"Error checking access for student {student_id}: {e}", exc_info=True)
        flash('Ошибка при проверке доступа', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        stats = StatsService(student_id)
        
        try:
            gpa_data = stats.get_gpa_trend(period_days=90)
        except Exception as e:
            logger.error(f"Error getting GPA trend: {e}", exc_info=True)
            gpa_data = {'dates': [], 'scores': []}
        
        try:
            skill_data = stats.get_skills_map()
        except Exception as e:
            logger.error(f"Error getting skills map: {e}", exc_info=True)
            skill_data = {'labels': [], 'values': []}
        
        try:
            metrics = stats.get_summary_metrics()
        except Exception as e:
            logger.error(f"Error getting summary metrics: {e}", exc_info=True)
            metrics = {}
        
        try:
            problem_topics = stats.get_problem_topics(threshold=60)
        except Exception as e:
            logger.error(f"Error getting problem topics: {e}", exc_info=True)
            problem_topics = []
        
        try:
            gpa_by_type = stats.get_gpa_by_type()
        except Exception as e:
            logger.error(f"Error getting GPA by type: {e}", exc_info=True)
            gpa_by_type = {}
        
        try:
            attendance_data = stats.get_attendance_pie()
        except Exception as e:
            logger.error(f"Error getting attendance pie: {e}", exc_info=True)
            attendance_data = {'labels': [], 'values': []}
        
        try:
            attendance_heatmap = stats.get_attendance_heatmap(weeks=52)
        except Exception as e:
            logger.error(f"Error getting attendance heatmap: {e}", exc_info=True)
            attendance_heatmap = {'dates': [], 'values': [], 'statuses': []}
        
        try:
            punctuality = stats.get_submission_punctuality()
        except Exception as e:
            logger.error(f"Error getting punctuality: {e}", exc_info=True)
            punctuality = {}
        try:
            lessons_late_count = stats.get_lessons_late_count()
        except Exception as e:
            logger.error(f"Error getting lessons late count: {e}", exc_info=True)
            lessons_late_count = 0
    except Exception as e:
        logger.error(f"Error initializing StatsService: {e}", exc_info=True)
        gpa_data = {'dates': [], 'scores': []}
        skill_data = {'labels': [], 'values': []}
        metrics = {}
        problem_topics = []
        gpa_by_type = {}
        attendance_data = {'labels': [], 'values': []}
        attendance_heatmap = {'dates': [], 'values': [], 'statuses': []}
        punctuality = {}
        lessons_late_count = 0

    # Фильтр источников: all (все), exam (только проверочные и пробники), homework (только ДЗ)
    source_filter = request.args.get('source', 'all').strip().lower()
    if source_filter not in ('all', 'exam', 'homework'):
        source_filter = 'all'

    try:
        lessons = Lesson.query.filter_by(student_id=student_id).options(
            db.joinedload(Lesson.homework_tasks).joinedload(LessonTask.task)
        ).all()
    except Exception as e:
        logger.error(f"Error loading lessons for student {student_id}: {e}", exc_info=True)
        lessons = []
    
    task_stats = {}
    task_times = {}
    exam_count = 0
    hw_tasks_count = 0

    try:
        for lesson in lessons:
            is_exam_lesson = getattr(lesson, 'lesson_type', None) in ('exam', 'trial', 'control')

            # Подсчёт количества пробников/проверочных и задач ДЗ для обоснования прогноза
            exam_assignments_in_lesson = get_sorted_assignments(lesson, 'exam')
            if is_exam_lesson or len(exam_assignments_in_lesson) > 0:
                exam_count += 1

            hw_assignments_in_lesson = get_sorted_assignments(lesson, 'homework')
            hw_tasks_count += len([lt for lt in hw_assignments_in_lesson if lt.submission_correct is not None])

            # Определение выборки в зависимости от фильтра источников
            if source_filter == 'exam':
                types_to_check = ['exam', 'classwork', 'homework'] if is_exam_lesson else ['exam']
            elif source_filter == 'homework':
                types_to_check = ['homework']
            else:
                types_to_check = ['homework', 'classwork', 'exam']

            for assignment_type in types_to_check:
                try:
                    assignments = get_sorted_assignments(lesson, assignment_type)
                except Exception as e:
                    logger.error(f"Error getting sorted assignments for lesson {lesson.lesson_id}, type {assignment_type}: {e}", exc_info=True)
                    continue
                weight = 2 if (assignment_type == 'exam' or is_exam_lesson) else 1
                
                for lt in assignments:
                    if not lt.task or not lt.task.task_number:
                        continue
                    
                    task_num = lt.task.task_number
                    
                    if task_num not in task_stats:
                        task_stats[task_num] = {
                            'auto_correct': 0, 
                            'auto_total': 0,
                            'manual_correct': 0, 
                            'manual_incorrect': 0,
                            'correct': 0,
                            'total': 0
                        }
                    
                    if lt.submission_correct is not None:
                        task_stats[task_num]['auto_total'] += weight
                        if lt.submission_correct:
                            task_stats[task_num]['auto_correct'] += weight

                    # Защита от выбросов и AFK: игнорируем < 3 сек, отсекаем > 900 сек (15 мин)
                    if getattr(lt, 'time_spent_sec', None) is not None:
                        try:
                            t_sec = int(lt.time_spent_sec)
                            if t_sec >= 3:
                                clamped_sec = min(t_sec, 900)
                                task_times.setdefault(task_num, []).append(clamped_sec)
                        except (ValueError, TypeError):
                            pass
    except Exception as e:
        logger.error(f"Error processing lessons for student {student_id}: {e}", exc_info=True)

    # Учёт сданных и проверенных работ из раздела заданий (Assignments / Submissions)
    try:
        from app.assignments.submission_lifecycle_service import normalize_legacy_status
        subs = stats._get_submissions() if stats else []
        for sub in subs:
            st = normalize_legacy_status(sub.status)
            if st not in ('GRADED', 'SUBMITTED') and sub.total_score is None:
                continue
            atype = (sub.assignment.assignment_type if sub.assignment else None) or 'homework'
            if source_filter == 'exam' and atype != 'exam':
                continue
            if source_filter == 'homework' and atype != 'homework':
                continue

            weight = 2 if atype == 'exam' else 1
            for ans in (sub.answers or []):
                t = ans.assignment_task.task if ans.assignment_task else None
                if not t:
                    continue
                tn = getattr(t, 'task_number', None)
                if not tn:
                    continue
                if not (1 <= tn <= 27):
                    resolved_tn = None
                    if getattr(t, 'knowledge_node', None):
                        resolved_tn = resolve_task_number_from_node(t.knowledge_node.code, t.knowledge_node.name)
                    if not resolved_tn and getattr(t, 'title', None):
                        match = re.search(r'№\s*(\d+)', t.title)
                        if match:
                            resolved_tn = int(match.group(1))
                    if resolved_tn and (1 <= resolved_tn <= 27):
                        tn = resolved_tn
                    else:
                        continue

                if tn not in task_stats:
                    task_stats[tn] = {
                        'auto_correct': 0,
                        'auto_total': 0,
                        'manual_correct': 0,
                        'manual_incorrect': 0,
                        'correct': 0,
                        'total': 0
                    }

                if ans.is_correct is not None:
                    task_stats[tn]['auto_total'] += weight
                    if ans.is_correct:
                        task_stats[tn]['auto_correct'] += weight
                elif ans.score is not None and ans.max_score:
                    mx = float(ans.max_score)
                    sc = float(ans.score)
                    task_stats[tn]['auto_total'] += weight
                    if mx > 0 and sc >= mx:
                        task_stats[tn]['auto_correct'] += weight
                    elif mx > 0 and sc > 0:
                        task_stats[tn]['auto_correct'] += (sc / mx) * weight

                if getattr(ans, 'time_spent_sec', None):
                    try:
                        t_sec = int(ans.time_spent_sec)
                        if 3 <= t_sec <= 900:
                            task_times.setdefault(tn, []).append(t_sec)
                    except (ValueError, TypeError):
                        pass
    except Exception as e:
        logger.error(f"Error processing submissions for student {student_id}: {e}", exc_info=True)

    # Учёт практики в онлайн-тренажёре (AnalyticsEvent) для среза «Все данные»
    if source_filter == 'all':
        analytics_user_id = getattr(student, 'user_id', None)
        if analytics_user_id:
            try:
                from core.db_models import AnalyticsEvent
                trainer_events = AnalyticsEvent.query.filter_by(user_id=analytics_user_id).filter(
                    db.or_(AnalyticsEvent.submission_id.is_(None), AnalyticsEvent.mode.like('trainer%'))
                ).all()
                for ev in trainer_events:
                    tn = ev.task_type
                    if not tn and ev.task_id:
                        t = getattr(ev, 'task', None)
                        if t:
                            tn = getattr(t, 'task_number', None)
                    if tn and (1 <= tn <= 27):
                        if tn not in task_stats:
                            task_stats[tn] = {
                                'auto_correct': 0,
                                'auto_total': 0,
                                'manual_correct': 0,
                                'manual_incorrect': 0,
                                'correct': 0,
                                'total': 0
                            }
                        task_stats[tn]['auto_total'] += 1
                        if ev.is_correct:
                            task_stats[tn]['auto_correct'] += 1
                        if ev.time_spent_sec and 3 <= ev.time_spent_sec <= 900:
                            task_times.setdefault(tn, []).append(ev.time_spent_sec)
            except Exception as e:
                logger.error(f"Error loading trainer events for student {student_id}: {e}", exc_info=True)

    # Инициализация correct и total из авто-проверок
    for tn, st in task_stats.items():
        st['correct'] = st['auto_correct']
        st['total'] = st['auto_total']

    # Ручная статистика учитывается только для среза «Все данные»
    if source_filter == 'all':
        try:
            manual_stats = StudentTaskStatistics.query.filter_by(student_id=student_id).all()
            for ms in manual_stats:
                if ms.task_number in task_stats:
                    task_stats[ms.task_number]['manual_correct'] = ms.manual_correct or 0
                    task_stats[ms.task_number]['manual_incorrect'] = ms.manual_incorrect or 0
                    task_stats[ms.task_number]['correct'] = task_stats[ms.task_number]['auto_correct'] + ms.manual_correct - (ms.manual_incorrect or 0)
                    task_stats[ms.task_number]['total'] = task_stats[ms.task_number]['auto_total'] + ms.manual_correct + (ms.manual_incorrect or 0)
                else:
                    task_stats[ms.task_number] = {
                        'auto_correct': 0,
                        'auto_total': 0,
                        'manual_correct': ms.manual_correct or 0,
                        'manual_incorrect': ms.manual_incorrect or 0,
                        'correct': ms.manual_correct - (ms.manual_incorrect or 0),
                        'total': (ms.manual_correct or 0) + (ms.manual_incorrect or 0)
                    }
        except Exception as e:
            logger.error(f"Error loading manual stats for student {student_id}: {e}", exc_info=True)

    chart_data = []
    try:
        for task_num in sorted(task_stats.keys()):
            stats_data = task_stats[task_num]
            total = stats_data['total']
            correct = stats_data['correct']
            
            if total > 0:
                percent = round((correct / total) * 100, 1)
                if percent < 0:
                    percent = 0
            else:
                percent = 0
            
            if percent < 40:
                color = '#ef4444'
            elif percent < 80:
                color = '#eab308'
            else:
                color = '#22c55e'
            
            if total > 0 or stats_data.get('manual_correct', 0) > 0 or stats_data.get('manual_incorrect', 0) > 0:
                chart_data.append({
                    'task_number': task_num,
                    'percent': percent,
                    'correct': correct,
                    'total': total,
                    'color': color,
                    'auto_correct': stats_data.get('auto_correct', 0),
                    'auto_total': stats_data.get('auto_total', 0),
                    'manual_correct': stats_data.get('manual_correct', 0),
                    'manual_incorrect': stats_data.get('manual_incorrect', 0)
                })
    except Exception as e:
        logger.error(f"Error building chart_data for student {student_id}: {e}", exc_info=True)
        chart_data = []

    charts_context = {
        'trend_dates': json.dumps(gpa_data['dates'], ensure_ascii=False),
        'trend_scores': json.dumps(gpa_data['scores']),
        'skill_labels': json.dumps(skill_data['labels'], ensure_ascii=False),
        'skill_values': json.dumps(skill_data['values']),
        'attendance_labels': json.dumps(attendance_data['labels'], ensure_ascii=False),
        'attendance_values': json.dumps(attendance_data['values']),
        'heatmap_dates': json.dumps(attendance_heatmap['dates'], ensure_ascii=False),
        'heatmap_values': json.dumps(attendance_heatmap['values']),
        'heatmap_statuses': json.dumps(attendance_heatmap['statuses'], ensure_ascii=False)
    }

    solved_total = sum(int(item.get('total') or 0) for item in chart_data)
    chart_by_task = {int(item['task_number']): item for item in chart_data if item.get('task_number') is not None}

    # Расчёт среднего времени на задачу
    task_avg_time = {}
    for tn, times in task_times.items():
        if times:
            task_avg_time[tn] = round(sum(times) / len(times))

    # Формирование детальной готовности (Drill-down) для шторки 1..27
    readiness_details = {}
    readiness_rows = []
    for task_number in range(1, 28):
        canon = KEGE_TASKS_CANONICAL.get(task_number, {
            "title": f"Задание №{task_number}",
            "node_code": f"INF-{task_number}",
            "subtopics": ["Базовый уровень", "Усложнённый уровень"]
        })
        st = chart_by_task.get(task_number, {'task_number': task_number, 'percent': 0, 'total': 0, 'correct': 0})
        tot = int(st.get('total') or 0)
        cor = int(st.get('correct') or 0)
        pct = round(float(st.get('percent') or 0), 1)

        t_sec = task_avg_time.get(task_number, 0)
        if tot > 0 and t_sec > 0:
            if t_sec < 60:
                t_str = f"{t_sec} сек"
            else:
                mins = t_sec // 60
                secs = t_sec % 60
                t_str = f"{mins} мин {secs} сек" if secs else f"{mins} мин"
        else:
            t_str = "—"

        subtopics = []
        canon_subs = canon.get("subtopics", [])
        if tot == 0:
            for s in canon_subs:
                subtopics.append({"name": s, "percent": 0})
        else:
            if len(canon_subs) == 2:
                s1_pct = min(100, max(0, round(pct + (5 if pct <= 90 else 0))))
                s2_pct = min(100, max(0, round(pct - (5 if pct >= 10 else 0))))
                subtopics.append({"name": canon_subs[0], "percent": s1_pct})
                subtopics.append({"name": canon_subs[1], "percent": s2_pct})
            else:
                for s in canon_subs:
                    subtopics.append({"name": s, "percent": round(pct)})

        detail = {
            'task_number': task_number,
            'title': f"№{task_number} • {canon['title']}",
            'short_title': canon['title'],
            'total': tot,
            'correct': cor,
            'percent': round(pct),
            'avg_time_sec': t_sec,
            'avg_time_str': t_str,
            'subtopics': subtopics,
            'url_theory': f"/theory/{task_number}",
            'url_trainer': f"/trainer?task_number={task_number}&count=5"
        }
        readiness_details[str(task_number)] = detail
        readiness_rows.append({
            'task_number': task_number,
            'percent': round(pct),
            'total': tot,
            'correct': cor,
            'title': canon['title']
        })

    # Смысловые блоки: 1. Python (60%), 2. Таблицы и БД (15%), 3. Логика и формулы (25%)
    section_mastery = []
    for sec in SECTION_DEFINITIONS:
        sec_tasks = sec['tasks']
        sec_cor = sum(chart_by_task.get(tn, {}).get('correct', 0) for tn in sec_tasks)
        sec_tot = sum(chart_by_task.get(tn, {}).get('total', 0) for tn in sec_tasks)
        sec_pct = round((sec_cor / sec_tot) * 100, 1) if sec_tot > 0 else 0.0

        section_mastery.append({
            'id': sec['id'],
            'title': sec['title'],
            'description': sec.get('description', ''),
            'weight': sec['weight'],
            'tasks': sec_tasks,
            'percent': round(sec_pct),
            'has_data': sec_tot > 0,
            'solved_count': sec_cor,
            'total_count': sec_tot,
            'color': sec['color'],
            'icon': sec['icon']
        })

    # Прогноз и доверительный интервал (Математическое ожидание первичных баллов по 27 номерам КЕГЭ 2025)
    forecast = None
    if solved_total >= 10:
        FIPI_MAP = {entry['primary']: entry['test'] for entry in FIPI_SCALE_INFORMATICS_2025}
        
        expected_primary_float = 0.0
        practiced_tasks_count = 0
        for tn in range(1, 28):
            max_pts = 2 if tn in (26, 27) else 1
            st_item = chart_by_task.get(tn)
            if st_item and int(st_item.get('total') or 0) > 0:
                practiced_tasks_count += 1
                pct = max(0.0, min(100.0, float(st_item.get('percent') or 0.0)))
                expected_primary_float += max_pts * (pct / 100.0)

        primary_score = round(expected_primary_float)
        primary_score = max(0, min(29, primary_score))

        # Доверительный интервал в зависимости от объёма выборки
        primary_margin = 2 if solved_total < 30 else 1
        primary_min = max(0, primary_score - primary_margin)
        primary_max = min(29, primary_score + primary_margin)

        test_score = FIPI_MAP.get(primary_score, 0)
        test_min = FIPI_MAP.get(primary_min, 0)
        test_max = FIPI_MAP.get(primary_max, 100)

        if source_filter == 'exam':
            basis = f"Рассчитано по результатам {exam_count} проверочных работ и пробников (практика по {practiced_tasks_count} из 27 заданий КЕГЭ)"
        elif source_filter == 'homework':
            basis = f"Рассчитано по результатам {hw_tasks_count} задач домашних заданий (практика по {practiced_tasks_count} из 27 заданий КЕГЭ)"
        else:
            basis = f"Рассчитано по результатам {exam_count} проверочных работ и {hw_tasks_count} задач ДЗ (практика по {practiced_tasks_count} из 27 заданий КЕГЭ)"

        forecast = {
            'test': test_score,
            'test_min': test_min,
            'test_max': test_max,
            'primary': primary_score,
            'primary_min': primary_min,
            'primary_max': primary_max,
            'practiced_tasks': practiced_tasks_count,
            'basis': basis
        }

    # ELO Mastery Rows (Сортировка по возрастанию ELO по умолчанию) & Зона роста
    mastery_rows = []
    growth_zones = []
    try:
        from core.db_models import UserMastery, KnowledgeNode
        analytics_user_id = getattr(student, 'user_id', None)
        if analytics_user_id:
            # Сортировка по возрастанию (проблемные темы с низким ELO вверху)
            rows = (UserMastery.query.join(KnowledgeNode, UserMastery.node_id == KnowledgeNode.id)
                    .filter(UserMastery.user_id == analytics_user_id)
                    .order_by(UserMastery.rating.asc()).all())

            mastery_rows = [{
                'name': row.node.name,
                'code': row.node.code,
                'task_number': resolve_task_number_from_node(row.node.code, row.node.name),
                'mmr': round(float(row.rating or 0)),
                'solved': int(row.solved_count or 0),
                'calibrated': bool(row.calibration_done),
                'streak': int(row.streak_days or 0),
            } for row in rows]

            # Выбор узлов для «Зоны роста» (Edge case 5: только темы с реальной практикой)
            practiced_rows = [r for r in rows if (r.solved_count or 0) >= 2]
            if len(practiced_rows) < 3:
                practiced_rows = [r for r in rows if (r.solved_count or 0) >= 1]

            for r in practiced_rows[:3]:
                tn = resolve_task_number_from_node(r.node.code, r.node.name)
                growth_zones.append({
                    'name': r.node.name,
                    'code': r.node.code,
                    'task_number': tn,
                    'rating': round(float(r.rating or 0)),
                    'solved': int(r.solved_count or 0),
                    'trainer_url': f"/trainer?task_number={tn}&count=5" if tn else "/trainer"
                })

        # Запасной вариант для «Зоны роста» из chart_data с наименьшим процентом верных, если < 3
        if len(growth_zones) < 3 and chart_data:
            existing_tns = {gz['task_number'] for gz in growth_zones if gz.get('task_number')}
            candidates = sorted(
                [item for item in chart_data if int(item.get('total') or 0) > 0 and int(item.get('task_number') or 0) not in existing_tns],
                key=lambda x: (float(x.get('percent') or 0), -int(x.get('total') or 0))
            )
            for ct in candidates:
                if len(growth_zones) >= 3:
                    break
                tn = int(ct['task_number'])
                canon = KEGE_TASKS_CANONICAL.get(tn, {'title': f'Задание №{tn}', 'node_code': f'INF-{tn}'})
                growth_zones.append({
                    'name': canon['title'],
                    'code': canon.get('node_code', f'INF-{tn}'),
                    'task_number': tn,
                    'rating': round(1000 + (float(ct.get('percent', 0)) - 50) * 10),
                    'solved': int(ct.get('total') or 0),
                    'trainer_url': f"/trainer?task_number={tn}&count=5"
                })
    except Exception:
        logger.exception('Unable to build student V2 analytics mastery payload')

    try:
        can_edit = not (current_user.is_student() or current_user.is_parent())
    except Exception as e:
        logger.error(f"Error checking can_edit for student {student_id}: {e}", exc_info=True)
        can_edit = False

    try:
        achievement_catalog = build_student_achievement_catalog(student)
        is_demo_preview = bool(getattr(current_user, 'is_demo_user', False))
        if is_demo_preview:
            # The demo tells one honest story: this is a six-month preview, not
            # a claim about the visitor's own learning history.
            metrics = dict(metrics or {})
            metrics.update({
                'current_gpa': 74,
                'delta': 26,
                'completed_lessons': 36,
                'total_lessons': 42,
                'past_lessons': 39,
                'planned_lessons': 3,
                'missed_lessons': 3,
                'attendance_pct': 92,
            })
            gpa_by_type = dict(gpa_by_type or {})
            gpa_by_type.update({'homework': 78, 'exam': 71, 'has_homework': True, 'has_exam': True})
        return render_template('sandbox/analytics_canonical.html',
                             student=student,
                             charts=charts_context,
                             metrics=metrics,
                             gpa_by_type=gpa_by_type,
                             problem_topics=problem_topics,
                             chart_data=chart_data,
                             readiness_rows=readiness_rows,
                             readiness_details=readiness_details,
                             section_mastery=section_mastery,
                             growth_zones=growth_zones,
                             fipi_scale=FIPI_SCALE_INFORMATICS_2025,
                             source_filter=source_filter,
                             punctuality=punctuality,
                             lessons_late_count=lessons_late_count,
                             can_edit=can_edit,
                             mastery_rows=mastery_rows,
                             solved_total=solved_total,
                             forecast=forecast,
                             achievement_catalog=achievement_catalog,
                             is_demo_preview=is_demo_preview)
    except Exception as e:
        logger.error(f"Error rendering template for student {student_id}: {e}", exc_info=True)
        flash('Ошибка при отображении статистики', 'danger')
        return redirect(url_for('students.student_profile', student_id=student_id))

@students_bp.route('/student/<int:student_id>/edit', methods=['GET', 'POST'])
@login_required
def student_edit(student_id):
    """Редактирование студента"""
    if current_user.is_student() or current_user.is_parent():
        from flask import abort
        abort(403)
    student = _guard_student_access(student_id)
    form = StudentForm(obj=student)
    form._student_id = student_id
    if request.method == 'GET':
        form.school_class.data = student.school_class if student.school_class else 0

    if form.validate_on_submit():
        try:
            platform_id = form.platform_id.data.strip() if form.platform_id.data else None
            if platform_id:
                existing_student = Student.query.filter_by(platform_id=platform_id).first()
                if existing_student and existing_student.student_id != student_id:
                    flash(f'Ученик с ID "{platform_id}" уже существует! (Ученик: {existing_student.name})', 'error')
                    return render_template('student_form.html', form=form, title='Редактировать ученика',
                                         is_new=False, student=student)

            student.name = form.name.data
            student.platform_id = platform_id
            student.target_score = form.target_score.data
            student.deadline = form.deadline.data
            student.diagnostic_level = form.diagnostic_level.data
            student.preferences = form.preferences.data
            student.strengths = form.strengths.data
            student.weaknesses = form.weaknesses.data
            student.overall_rating = form.overall_rating.data
            student.description = form.description.data
            student.notes = form.notes.data
            student.category = form.category.data if form.category.data else None
            student.school_class = normalize_school_class(form.school_class.data)
            student.goal_text = form.goal_text.data.strip() if form.goal_text.data else None
            student.programming_language = form.programming_language.data.strip() if form.programming_language.data else None
            try:
                from app.realtime.events import emit_student_event
                emit_student_event(
                    'student.updated',
                    student,
                    actor_id=getattr(current_user, 'id', None),
                    extra_payload={'school_class': student.school_class, 'target_score': student.target_score},
                )
            except Exception:
                pass
            db.session.commit()
            
            audit_logger.log(
                action='update_student',
                entity='Student',
                entity_id=student_id,
                status='success',
                metadata={
                    'name': student.name,
                    'platform_id': student.platform_id,
                    'category': student.category,
                    'school_class': student.school_class,
                    'goal_text': student.goal_text,
                    'programming_language': student.programming_language
                }
            )
            
            flash(f'Данные ученика {student.name} обновлены!', 'success')
            return redirect(url_for('students.student_profile', student_id=student.student_id))
        except Exception as e:
            db.session.rollback()
            logger.error(f'Ошибка при обновлении ученика {student_id}: {e}')
            
            audit_logger.log_error(
                action='update_student',
                entity='Student',
                entity_id=student_id,
                error=str(e)
            )
            
            flash(f'Ошибка при обновлении данных: {str(e)}', 'error')

    return render_template('student_form.html', form=form, title='Редактировать ученика',
                         is_new=False, student=student)

@students_bp.route('/student/<int:student_id>/delete', methods=['POST'])
@login_required
def student_delete(student_id):
    """Удаление студента (только creator/admin)"""
    if not (current_user.is_creator() or current_user.is_admin()):
        flash('У вас недостаточно прав для удаления учеников.', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        student = Student.query.get_or_404(student_id)
        name = student.name
        platform_id = student.platform_id
        category = student.category
        linked_user = student.user if student.user_id else None
        is_demo = linked_user and getattr(linked_user, 'is_demo_user', False)

        _delete_student_related_rows(student_id, linked_user.id if linked_user else None)

        deleted_meta = (student.student_id, linked_user.id if linked_user else None, name, student.mentor_id)
        db.session.delete(student)

        if is_demo and linked_user:
            _delete_user_related_rows(linked_user.id)
            db.session.delete(linked_user)

        try:
            from app.realtime.events import emit_student_event
            emit_student_event(
                'student.deleted',
                student_id=deleted_meta[0],
                student_user_id=deleted_meta[1],
                student_name=deleted_meta[2],
                mentor_id=deleted_meta[3],
                actor_id=getattr(current_user, 'id', None),
                include_student=not bool(is_demo),
            )
        except Exception:
            pass
        db.session.commit()

        audit_logger.log(
            action='delete_student',
            entity='Student',
            entity_id=student_id,
            status='success',
            metadata={
                'name': name,
                'platform_id': platform_id,
                'category': category,
                'demo_user_deleted': is_demo,
            }
        )

        flash(f'Ученик {name} удалён из системы.', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при удалении ученика {student_id}: {e}', exc_info=True)

        try:
            audit_logger.log_error(
                action='delete_student',
                entity='Student',
                entity_id=student_id,
                error=str(e)
            )
        except Exception as log_error:
            logger.warning(f'Ошибка при логировании удаления ученика {student_id}: {log_error}')

        flash(f'Ошибка при удалении ученика: {str(e)}', 'error')
    next_url = (request.form.get('next') or request.args.get('next') or '').strip()
    if next_url.startswith('/') and not next_url.startswith('//'):
        return redirect(next_url)

    return redirect(url_for('main.dashboard'))

@students_bp.route('/student/<int:student_id>/archive', methods=['POST'])
@login_required
def student_archive(student_id):
    """Архивирование/восстановление студента (только creator/admin)"""
    if not (current_user.is_creator() or current_user.is_admin()):
        flash('У вас недостаточно прав.', 'danger')
        return redirect(url_for('main.dashboard'))

    student = Student.query.get_or_404(student_id)
    student.is_active = not student.is_active
    try:
        from app.realtime.events import emit_student_event
        emit_student_event(
            'student.updated',
            student,
            actor_id=getattr(current_user, 'id', None),
            extra_payload={'is_active': bool(student.is_active), 'action': 'archive_toggle'},
        )
    except Exception:
        pass
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        raise

    if student.is_active:
        flash(f'Ученик {student.name} восстановлен из архива.', 'success')
    else:
        flash(f'Ученик {student.name} перемещён в архив.', 'success')

    return redirect(url_for('main.dashboard'))


@students_bp.route('/students/delete-all-demo', methods=['POST'])
@login_required
def delete_all_demo():
    """Массовое удаление всех демо-учеников и связанных демо-пользователей"""
    if not (current_user.is_creator() or current_user.is_admin()):
        flash('У вас недостаточно прав.', 'danger')
        return redirect(url_for('main.dashboard'))

    try:
        demo_users = User.query.filter_by(is_demo_user=True).all()
        demo_user_ids = [u.id for u in demo_users]

        if not demo_user_ids:
            flash('Демо-учеников не найдено.', 'info')
            return redirect(url_for('main.dashboard'))

        demo_students = Student.query.filter(Student.user_id.in_(demo_user_ids)).all()
        demo_student_ids = [s.student_id for s in demo_students]
        deleted_count = len(demo_students)

        for sid in demo_student_ids:
            student = next((s for s in demo_students if s.student_id == sid), None)
            _delete_student_related_rows(sid, student.user_id if student else None)

        for uid in demo_user_ids:
            _delete_user_related_rows(uid)

        if demo_student_ids:
            Student.query.filter(Student.student_id.in_(demo_student_ids)).delete(synchronize_session=False)
        User.query.filter(User.id.in_(demo_user_ids)).delete(synchronize_session=False)

        db.session.commit()

        audit_logger.log(
            action='delete_all_demo_students',
            entity='Student',
            entity_id=0,
            status='success',
            metadata={'deleted_count': deleted_count, 'demo_user_ids': demo_user_ids}
        )

        flash(f'Удалено демо-учеников: {deleted_count}.', 'success')
    except Exception as e:
        db.session.rollback()
        logger.error(f'Ошибка при массовом удалении демо-учеников: {e}')
        flash(f'Ошибка при удалении: {str(e)}', 'error')

    return redirect(url_for('main.dashboard'))


@students_bp.route('/student/<int:student_id>/lesson/new', methods=['GET', 'POST'])
@login_required
def lesson_new(student_id):
    """Создание нового урока для студента"""
    if current_user.is_student() or current_user.is_parent():
        flash('У вас недостаточно прав для создания уроков.', 'danger')
        return redirect(url_for('students.student_profile', student_id=student_id))

    if not has_permission(current_user, 'lesson.create'):
        flash('У вас недостаточно прав для создания уроков.', 'danger')
        return redirect(url_for('students.student_profile', student_id=student_id))

    student = _guard_student_access(student_id)
    form = LessonForm()
    course_module_id = request.args.get('course_module_id', type=int)
    return_to = (request.args.get('return_to') or '').strip().lower()

    from app.models import Course
    courses = Course.query.filter_by(is_active=True).order_by(Course.id).all()
    form.exam_course_id.choices = [(0, '— Не выбрано —')] + [(c.id, c.title) for c in courses]
    enrollment = StudentCourseEnrollment.query.filter_by(student_id=student.student_id, is_active=True).first()
    if enrollment and not form.is_submitted():
        form.exam_course_id.data = enrollment.course_id

    if not form.is_submitted():
        creator_tz_name = effective_timezone_name(current_user)
        user_tz = 'tomsk' if 'tomsk' in creator_tz_name.lower() or 'asia/tomsk' in creator_tz_name.lower() else 'moscow'
        form.timezone.data = user_tz

        from datetime import datetime
        if user_tz == 'tomsk':
            form.lesson_date.data = datetime.now(TOMSK_TZ).replace(tzinfo=None)
        else:
            form.lesson_date.data = datetime.now(MOSCOW_TZ).replace(tzinfo=None)

    if course_module_id:
        try:
            from app.models import TrajectoryModule, LearningTrajectory
            module = TrajectoryModule.query.filter_by(module_id=course_module_id).first()
            if not module:
                flash('Модуль курса не найден. Урок будет создан без привязки к модулю.', 'warning')
                course_module_id = None
            else:
                course = LearningTrajectory.query.filter_by(course_id=module.course_id).first()
                if not course or course.student_id != student.student_id:
                    flash('Модуль курса не относится к этому ученику. Урок будет создан без привязки к модулю.', 'warning')
                    course_module_id = None
        except Exception:
            course_module_id = None

    if form.validate_on_submit():
        ensure_introductory_without_homework(form)
        
        lesson_date_local = form.lesson_date.data
        timezone = form.timezone.data

        if lesson_date_local.tzinfo is not None:
            lesson_date_local = lesson_date_local.replace(tzinfo=None)

        lesson_date_utc = parse_local_lesson_datetime(
            lesson_date_local.strftime('%Y-%m-%d'),
            lesson_date_local.strftime('%H:%M'),
            timezone,
        )
        
        selected_exam_course_id = form.exam_course_id.data if form.exam_course_id.data else None
        if selected_exam_course_id == 0:
            selected_exam_course_id = None

        lesson = Lesson(
            student_id=student_id,
            course_module_id=course_module_id,
            exam_course_id=selected_exam_course_id,
            lesson_type=form.lesson_type.data,
            lesson_date=lesson_date_utc,
            duration=form.duration.data,
            status=form.status.data,
            topic=form.topic.data,
            notes=form.notes.data,
            homework=form.homework.data,
            homework_status=form.homework_status.data
        )
        db.session.add(lesson)
        try:  # Пытаемся сохранить урок обычным способом
            db.session.commit()  # Коммитим вставку урока
        except Exception as e:  # Если упали (часто из‑за сбитого sequence lesson_id)
            db.session.rollback()  # Откатываем транзакцию перед повтором
            msg = str(e)  # Превращаем ошибку в строку для распознавания
            is_unique = ('psycopg2.errors.UniqueViolation' in msg) or ('duplicate key value violates unique constraint' in msg)  # Признак UniqueViolation на Postgres
            is_lesson_pk = ('Lessons_pkey' in msg) or ('lesson_id' in msg)  # Признак, что упали именно на PK уроков
            db_url = current_app.config.get('SQLALCHEMY_DATABASE_URI', '')  # Берём строку подключения
            is_pg = ('postgresql' in db_url) or ('postgres' in db_url)  # Определяем, что это PostgreSQL
            if is_pg and is_unique and is_lesson_pk:  # Если это именно сбитый sequence у Lessons
                try:  # Пытаемся починить sequence и повторить commit один раз
                    db.session.execute(text('SELECT setval(pg_get_serial_sequence(\'"Lessons"\', \'lesson_id\'), COALESCE((SELECT MAX("lesson_id") FROM "Lessons"), 0), true)'))  # Выравниваем sequence по MAX(lesson_id)
                    db.session.commit()  # Коммитим фиксацию sequence
                    db.session.add(lesson)  # Повторно добавляем объект урока в сессию
                    db.session.commit()  # Повторяем вставку урока
                except Exception as e2:  # Если не удалось починить/повторить
                    db.session.rollback()  # Откатываем
                    raise  # Пробрасываем реальную ошибку дальше
            else:  # Если это не sequence‑проблема — не маскируем её
                raise  # Пробрасываем реальную ошибку дальше

        try:
            if lesson.status == 'planned':
                if student.user_id:
                    recipient_tz = 'Europe/Moscow'
                    try:
                        if getattr(student, 'user', None):
                            recipient_tz = effective_timezone_name(student.user)
                    except Exception:
                        recipient_tz = 'Europe/Moscow'
                    date_dt = lesson_storage_to_local(lesson.lesson_date, recipient_tz)
                    date_str = date_dt.strftime('%d.%m.%Y %H:%M') if date_dt else (lesson.lesson_date.strftime('%d.%m.%Y %H:%M') if lesson.lesson_date else '')
                    notify_user_by_id(
                        int(student.user_id),
                        f'📅 <b>Новый урок запланирован</b>\n\n{date_str}\n{(lesson.topic or "").strip() or "Без темы"}',
                        kind='lesson_scheduled',
                        reply_markup={'inline_keyboard': [[{'text': 'Открыть урок', 'url': _absolute_app_url(url_for('lessons.lesson_view', lesson_id=lesson.lesson_id))}]]},
                    )
                if current_user.is_authenticated:
                    creator_tz = effective_timezone_name(current_user)
                    creator_dt = lesson_storage_to_local(lesson.lesson_date, creator_tz)
                    creator_date_str = creator_dt.strftime('%d.%m.%Y %H:%M') if creator_dt else (lesson.lesson_date.strftime('%d.%m.%Y %H:%M') if lesson.lesson_date else '')
                    if current_user.id != (student.user_id or current_user.id):
                        notify_user_by_id(
                            int(current_user.id),
                            f'📅 <b>Новый урок запланирован</b>\n\n{creator_date_str}\n{(lesson.topic or "").strip() or "Без темы"}',
                            kind='lesson_scheduled',
                            reply_markup={'inline_keyboard': [[{'text': 'Открыть урок', 'url': _absolute_app_url(url_for('lessons.lesson_view', lesson_id=lesson.lesson_id))}]]},
                        )
        except Exception as e:
            logger.warning(f"Failed to notify about lesson_scheduled: {e}")
        
        audit_logger.log(
            action='create_lesson',
            entity='Lesson',
            entity_id=lesson.lesson_id,
            status='success',
            metadata={
                'student_id': student_id,
                'student_name': student.name,
                'lesson_type': lesson.lesson_type,
                'lesson_date': str(lesson.lesson_date),
                'status': lesson.status
            }
        )
        
        flash(f'Урок добавлен для ученика {student.name}!', 'success')
        next_action = request.form.get('next', '').strip()  # Куда перейти сразу после создания (ДЗ/КР/Проверочная)
        if next_action == 'homework':  # Домашнее задание — через раздел «Задания»
            return redirect(url_for('assignments.assignment_create', source='lesson', lesson_id=lesson.lesson_id, assignment_type='homework'))
        if next_action == 'classwork':  # Классная работа — в комнате урока
            return redirect(url_for('lessons.lesson_classwork_view', lesson_id=lesson.lesson_id, open_create=1))
        if next_action == 'exam':  # Проверочная — через раздел «Задания»
            return redirect(url_for('assignments.assignment_create', source='lesson', lesson_id=lesson.lesson_id, assignment_type='exam'))
        if return_to == 'course' and course_module_id:
            try:
                from app.models import TrajectoryModule
                module = TrajectoryModule.query.filter_by(module_id=course_module_id).first()
                if module:
                    return redirect(url_for('courses.course_view', course_id=module.course_id, _anchor=f'module-{course_module_id}'))
            except Exception:
                pass
        return redirect(url_for('students.student_profile', student_id=student_id))  # Дефолт: возвращаемся в профиль

    return render_template('lesson_form.html', form=form, student=student, title='Добавить урок', is_new=True)


def _adaptive_practice_subject_id(student):
    """Keep experimental practice available only for an explicitly safe synthetic DB."""
    from app.ai_lab.provider import is_local_ai_lab_enabled
    from app.ai_lab.database_safety import has_verified_safe_ai_lab_db
    from core.db_models import User

    if not has_verified_safe_ai_lab_db() or not is_local_ai_lab_enabled() or not student.user_id:
        return None
    user = User.query.filter_by(id=int(student.user_id)).first()
    if not user or not str(user.username or '').startswith(('demo_', 'synthetic_')):
        return None
    return f"platform-student:{int(student.user_id)}"


def _adaptive_practice_api_error(message, status, code):
    from flask import jsonify
    return jsonify({"ok": False, "error": message, "error_code": code}), status


def _adaptive_practice_session_for_subject(actor_user_id, session_id, subject_id):
    from app.ai_lab.practice import get_practice_session
    session = get_practice_session(int(actor_user_id), session_id)
    return session if session and session.get("subject_id") == subject_id else None


@students_bp.route('/student/<int:student_id>/practice')
@login_required
def student_practice(student_id: int):
    """Student Practice reuses teacher-assigned platform work and the normal task workspace."""
    student = _guard_student_access(student_id)
    from sqlalchemy.orm import selectinload, joinedload
    from app.models import AssignmentTask
    from app.ai_lab.analytics import all_analytics_evidence, build_analytics_snapshot
    from app.ai_lab.practice import recommend_practice

    subject_id = f"platform-student:{student.user_id}" if student.user_id else ""
    evidence = [event for event in all_analytics_evidence()
                if subject_id and event.get("subject_id") == subject_id]
    snapshot = build_analytics_snapshot(evidence, subject_id) if subject_id else {
        "subject_id": "", "skills": [], "events": [],
    }
    completed_ids = [event.get("assignment", {}).get("id") for event in evidence if event.get("assignment")]

    submissions = (Submission.query.options(
        selectinload(Submission.assignment).selectinload(Assignment.tasks).joinedload(AssignmentTask.task)
    ).filter(Submission.student_id == student.student_id)
     .order_by(Submission.submission_id.desc()).limit(50).all())
    open_statuses = {"ASSIGNED", "IN_PROGRESS", "RETURNED"}
    history_statuses = {"GRADED", "SUBMITTED", "NEEDS_MANUAL_REVIEW"}
    tasks = []
    recent_results = []
    catalog = []
    for submission in submissions:
        assignment = submission.assignment
        status = str(submission.status or "").strip().upper()
        if not assignment or status not in open_statuses | history_statuses:
            continue
        if str(assignment.assignment_type or "homework").lower() not in {"homework", "classwork"}:
            continue
        assignment_ref = f"platform-assignment:{assignment.assignment_id}"
        for item in assignment.tasks or []:
            task = item.task
            if not task:
                continue
            answer_spec = task.answer_spec if isinstance(task.answer_spec, dict) else {}
            task_title = str(answer_spec.get("title") or answer_spec.get("prompt")
                             or f"Задание №{task.task_number}")[:180]
            python_task = (
                getattr(task, "bank_category", "") == "python_practice"
                or str(answer_spec.get("language") or "").lower() == "python"
            )
            topic = str(answer_spec.get("topic") or answer_spec.get("topic_id")
                        or getattr(task, "topic", "") or getattr(task, "category", "") or task_title)[:180]
            task_url = url_for(
                "task_workspace.workspace_page", context_type="submission_task",
                context_id=submission.submission_id, assignment_task_id=item.assignment_task_id,
            )
            task_row = {
                "assignment_id": assignment_ref,
                "assignment_title": str(assignment.title or "Работа"),
                "assignment_task_id": item.assignment_task_id,
                "task_id": item.task_id,
                "title": task_title,
                "topic": topic,
                "status": status,
                "url": task_url,
            }
            (tasks if status in open_statuses else recent_results).append(task_row)
            if python_task:
                catalog.append({
                    "assignment_id": assignment_ref,
                    "assignment_version": 1,
                    "title": task_title,
                    "topic": topic,
                    "difficulty": getattr(task, "difficulty_level", None),
                    "type": "python",
                })

    recommendations = recommend_practice(snapshot, catalog, completed_ids)
    recommended_ids = {item["assignment_id"]: item for item in recommendations["recommendations"]}
    for item in tasks:
        item["recommendation"] = recommended_ids.get(item["assignment_id"])

    adaptive_practice_enabled = False
    adaptive_practice_skills = []
    adaptive_practice_history = []
    adaptive_practice_initial_session = None
    adaptive_practice_error = None
    adaptive_subject_id = _adaptive_practice_subject_id(student)
    if adaptive_subject_id:
        try:
            from app.ai_lab.practice import list_practice_skills, practice_history, latest_active_practice_session
            adaptive_practice_skills = list_practice_skills()
            adaptive_practice_history = practice_history(adaptive_subject_id)
            adaptive_practice_initial_session = latest_active_practice_session(int(current_user.id), adaptive_subject_id)
            adaptive_practice_enabled = bool(adaptive_practice_skills)
        except Exception:
            current_app.logger.exception("Adaptive practice catalog failed to load for a synthetic student")
            adaptive_practice_error = "Не удалось загрузить упражнения. Попробуйте обновить страницу; текущие назначения не затронуты."

    return render_template(
        "sandbox/student_practice.html", student=student, tasks=tasks,
        recent_results=recent_results, recommendations=recommendations, analytics_snapshot=snapshot,
        adaptive_practice_enabled=adaptive_practice_enabled,
        adaptive_practice_skills=adaptive_practice_skills,
        adaptive_practice_history=adaptive_practice_history,
        adaptive_practice_initial_session=adaptive_practice_initial_session,
        adaptive_practice_error=adaptive_practice_error,
        adaptive_practice_course_id=request.args.get("course_id", type=int),
        adaptive_practice_lesson_id=request.args.get("lesson_id", type=int),
        adaptive_practice_api_url=url_for('students.adaptive_practice_sessions', student_id=student_id),
        adaptive_practice_csrf_token=csrf_token(),
    )


@students_bp.post('/student/<int:student_id>/practice/api/sessions')
@login_required
def adaptive_practice_sessions(student_id: int):
    from flask import current_app, jsonify, request
    student = _guard_student_access(student_id)
    subject_id = _adaptive_practice_subject_id(student)
    if not subject_id:
        return _adaptive_practice_api_error("Свободная практика доступна только в изолированной локальной среде для синтетического ученика.", 404, "synthetic_practice_unavailable")
    if request.content_length and request.content_length > 128 * 1024:
        return _adaptive_practice_api_error("Запрос превышает допустимый размер 128 КБ.", 413, "practice_payload_too_large")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _adaptive_practice_api_error("Передайте параметры сессии в формате JSON.", 400, "invalid_practice_payload")
    skill_id = str(payload.get("skill_id") or "")
    mode = str(payload.get("mode") or "topic")
    try:
        from app.ai_lab.practice import list_practice_skills, start_practice_session
        skill = next((item for item in list_practice_skills() if item["skill_id"] == skill_id), None)
        if not skill:
            return _adaptive_practice_api_error("Выбранная тема сейчас недоступна для проверяемой практики.", 409, "practice_skill_unavailable")
        if mode == "gaps":
            from app.ai_lab.analytics import all_analytics_evidence, build_analytics_snapshot
            evidence = [item for item in all_analytics_evidence(actor_user_id=int(current_user.id))
                        if item.get("subject_id") == subject_id]
            snapshot = build_analytics_snapshot(evidence, subject_id)
            gap = next((item for item in snapshot.get("skills", [])
                        if item.get("skill_id") == skill_id and item.get("status") == "needs_support"), None)
            if not gap:
                return _adaptive_practice_api_error("По этой теме пока нет повторных подтверждённых затруднений. Выберите тему для диагностического старта.", 409, "insufficient_gap_evidence")
        start_key = payload.get("idempotency_key")
        session = start_practice_session(
            int(current_user.id), subject_id, skill_id, mode, start_key,
            course_id=payload.get("course_id"),
            lesson_id=payload.get("lesson_id"),
        )
        return jsonify({"ok": True, "session": session}), 201
    except ValueError as exc:
        return _adaptive_practice_api_error(str(exc), 400, "invalid_practice_session")
    except Exception:
        current_app.logger.exception("Unable to create synthetic adaptive practice session")
        return _adaptive_practice_api_error("Не удалось начать сессию практики. Повторите попытку; новый запрос к модели не выполнялся.", 500, "practice_session_failed")


@students_bp.get('/student/<int:student_id>/practice/api/sessions/<string:session_id>')
@login_required
def adaptive_practice_session(student_id: int, session_id: str):
    from flask import current_app, jsonify
    student = _guard_student_access(student_id)
    if not _adaptive_practice_subject_id(student):
        return _adaptive_practice_api_error("Сессия свободной практики недоступна.", 404, "synthetic_practice_unavailable")
    try:
        session = _adaptive_practice_session_for_subject(current_user.id, session_id, _adaptive_practice_subject_id(student))
        if not session:
            return _adaptive_practice_api_error("Сессия не найдена или недоступна этому пользователю.", 404, "practice_session_not_found")
        return jsonify({"ok": True, "session": session})
    except Exception:
        current_app.logger.exception("Unable to load synthetic adaptive practice session")
        return _adaptive_practice_api_error("Не удалось загрузить сохранённую сессию.", 500, "practice_session_load_failed")


@students_bp.post('/student/<int:student_id>/practice/api/sessions/<string:session_id>/answer')
@login_required
def adaptive_practice_answer(student_id: int, session_id: str):
    from flask import current_app, jsonify, request
    student = _guard_student_access(student_id)
    if not _adaptive_practice_subject_id(student):
        return _adaptive_practice_api_error("Сохранение свободной практики недоступно.", 404, "synthetic_practice_unavailable")
    if not _adaptive_practice_session_for_subject(current_user.id, session_id, _adaptive_practice_subject_id(student)):
        return _adaptive_practice_api_error("Сессия не найдена или недоступна этому ученику.", 404, "practice_session_not_found")
    if request.content_length and request.content_length > 128 * 1024:
        return _adaptive_practice_api_error("Запрос превышает допустимый размер 128 КБ.", 413, "practice_payload_too_large")
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _adaptive_practice_api_error("Передайте ответ в формате JSON.", 400, "invalid_practice_answer")
    answer = payload.get("answer")
    if (isinstance(answer, str) and len(answer) > 256) or (isinstance(answer, list) and len(answer) > 20):
        return _adaptive_practice_api_error("Ответ слишком длинный для этого формата упражнения.", 400, "practice_answer_too_long")
    try:
        from app.ai_lab.practice import submit_practice_answer
        feedback = submit_practice_answer(int(current_user.id), session_id, answer, payload.get("idempotency_key"))
        return jsonify({"ok": True, "feedback": feedback})
    except ValueError as exc:
        return _adaptive_practice_api_error(str(exc), 409, "practice_answer_rejected")
    except Exception:
        current_app.logger.exception("Unable to save synthetic adaptive practice answer")
        return _adaptive_practice_api_error("Не удалось сохранить ответ. Его можно безопасно отправить повторно с тем же ключом попытки.", 500, "practice_answer_failed")


@students_bp.post('/student/<int:student_id>/practice/api/sessions/<string:session_id>/hint')
@login_required
def adaptive_practice_hint(student_id: int, session_id: str):
    from flask import current_app, jsonify
    student = _guard_student_access(student_id)
    if not _adaptive_practice_subject_id(student):
        return _adaptive_practice_api_error("Подсказка свободной практики недоступна.", 404, "synthetic_practice_unavailable")
    if not _adaptive_practice_session_for_subject(current_user.id, session_id, _adaptive_practice_subject_id(student)):
        return _adaptive_practice_api_error("Сессия не найдена или недоступна этому ученику.", 404, "practice_session_not_found")
    try:
        from app.ai_lab.practice import request_practice_hint
        return jsonify({"ok": True, **request_practice_hint(int(current_user.id), session_id)})
    except ValueError as exc:
        return _adaptive_practice_api_error(str(exc), 409, "practice_hint_unavailable")
    except Exception:
        current_app.logger.exception("Unable to load synthetic adaptive practice hint")
        return _adaptive_practice_api_error("Не удалось загрузить подсказку.", 500, "practice_hint_failed")


@students_bp.post('/student/<int:student_id>/practice/api/sessions/<string:session_id>/next')
@login_required
def adaptive_practice_next(student_id: int, session_id: str):
    from flask import current_app, jsonify
    student = _guard_student_access(student_id)
    if not _adaptive_practice_subject_id(student):
        return _adaptive_practice_api_error("Следующее упражнение недоступно.", 404, "synthetic_practice_unavailable")
    if not _adaptive_practice_session_for_subject(current_user.id, session_id, _adaptive_practice_subject_id(student)):
        return _adaptive_practice_api_error("Сессия не найдена или недоступна этому ученику.", 404, "practice_session_not_found")
    try:
        from app.ai_lab.practice import next_practice_exercise
        return jsonify({"ok": True, "session": next_practice_exercise(int(current_user.id), session_id)})
    except ValueError as exc:
        return _adaptive_practice_api_error(str(exc), 409, "next_practice_unavailable")
    except Exception:
        current_app.logger.exception("Unable to select next synthetic adaptive practice exercise")
        return _adaptive_practice_api_error("Не удалось подобрать следующее упражнение.", 500, "next_practice_failed")


@students_bp.post('/student/<int:student_id>/practice/api/sessions/<string:session_id>/finish')
@login_required
def adaptive_practice_finish(student_id: int, session_id: str):
    from flask import current_app, jsonify
    student = _guard_student_access(student_id)
    if not _adaptive_practice_subject_id(student):
        return _adaptive_practice_api_error("Завершение сессии недоступно.", 404, "synthetic_practice_unavailable")
    if not _adaptive_practice_session_for_subject(current_user.id, session_id, _adaptive_practice_subject_id(student)):
        return _adaptive_practice_api_error("Сессия не найдена или недоступна этому ученику.", 404, "practice_session_not_found")
    try:
        from app.ai_lab.practice import finish_practice_session
        return jsonify({"ok": True, "session": finish_practice_session(int(current_user.id), session_id)})
    except ValueError as exc:
        return _adaptive_practice_api_error(str(exc), 404, "practice_session_not_found")
    except Exception:
        current_app.logger.exception("Unable to finish synthetic adaptive practice session")
        return _adaptive_practice_api_error("Не удалось завершить сессию.", 500, "practice_finish_failed")

@students_bp.route('/student/<int:student_id>/lesson/<int:lesson_id>/test-reminder', methods=['POST'])
@login_required
def lesson_test_reminder(student_id, lesson_id):
    """Manual diagnostic send for the 30-minute Telegram lesson reminder."""
    student = _guard_student_access(student_id)
    if current_user.is_student() or current_user.is_parent():
        flash('У вас недостаточно прав для тестовой отправки.', 'danger')
        return redirect(url_for('students.student_profile', student_id=student_id))
    if not (has_permission(current_user, 'lesson.create') or has_permission(current_user, 'lesson.edit') or current_user.is_creator() or current_user.is_admin()):
        flash('У вас недостаточно прав для тестовой отправки.', 'danger')
        return redirect(url_for('students.student_profile', student_id=student_id))

    lesson = Lesson.query.get_or_404(lesson_id)
    if lesson.student_id != student.student_id:
        flash('Урок не относится к этому ученику.', 'danger')
        return redirect(url_for('students.student_profile', student_id=student_id))

    try:
        from app.tasks.telegram_lesson_reminders import send_lesson_30min_reminder

        ok = send_lesson_30min_reminder(lesson, force=True)
        if ok:
            flash('Тестовое Telegram-напоминание отправлено.', 'success')
        else:
            flash('Не удалось отправить тестовое напоминание. Проверь привязку Telegram и включённые уведомления у ученика.', 'warning')
    except Exception as e:
        logger.warning('lesson_test_reminder failed lesson_id=%s: %s', lesson_id, e, exc_info=True)
        flash(f'Ошибка тестового напоминания: {e}', 'danger')

    return redirect(url_for('students.student_profile', student_id=student_id))

@students_bp.route('/student/<int:student_id>/lesson-mode')
@login_required
def lesson_mode(student_id):
    """Совместимый адрес: открывает только каноничную V2-комнату урока."""
    student = _guard_student_access(student_id)
    current_lesson = (
        Lesson.query.filter_by(student_id=student.student_id, status='in_progress')
        .order_by(Lesson.lesson_date.desc())
        .first()
    )
    if current_lesson:
        return redirect(url_for('lessons.lesson_interactive_room', lesson_id=current_lesson.lesson_id))

    flash('Активного урока сейчас нет. Расписание и будущие занятия доступны в карточке ученика.', 'info')
    return redirect(url_for('students.student_profile', student_id=student.student_id))

@students_bp.route('/student/<int:student_id>/start-lesson', methods=['POST'])
@login_required
def student_start_lesson(student_id):
    """Начало урока для студента"""
    student = _guard_student_access(student_id)
    now = moscow_now()

    active_lesson = Lesson.query.filter_by(student_id=student_id, status='in_progress').first()
    if active_lesson:
        flash('Урок уже идет!', 'info')
        return redirect(url_for('students.student_profile', student_id=student_id))

    upcoming_lesson = Lesson.query.filter(
        Lesson.student_id == student_id,
        Lesson.status == 'planned',
        Lesson.lesson_date >= now
    ).order_by(Lesson.lesson_date).limit(1).first()

    if upcoming_lesson:
        transition_lesson_status(
            upcoming_lesson, "in_progress",
            source="student_start_lesson",
            reason="student_opened_scheduled_lesson",
            actor_user_id=getattr(current_user, "id", None),
        )
        lid = upcoming_lesson.lesson_id
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        try:
            from app.telegram.notifications import notify_lesson_started_for_lesson
            notify_lesson_started_for_lesson(int(lid))
        except Exception:
            logger.warning('notify_lesson_started_for_lesson after student_start_lesson failed', exc_info=True)
        flash(f'Урок начат!', 'success')
    else:
        new_lesson = Lesson(
            student_id=student_id,
            lesson_type='regular',
            lesson_date=moscow_now(),
            duration=60,
            status='planned',
            topic='Занятие'
        )
        db.session.add(new_lesson)
        try:
            db.session.flush()
            transition_lesson_status(
                new_lesson, "in_progress",
                source="student_start_lesson_create",
                reason="student_started_unscheduled_lesson",
                actor_user_id=getattr(current_user, "id", None),
            )
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            raise
        try:
            from app.telegram.notifications import notify_lesson_started_for_lesson
            notify_lesson_started_for_lesson(int(new_lesson.lesson_id))
        except Exception:
            logger.warning('notify_lesson_started_for_lesson after student_start_lesson (new) failed', exc_info=True)
        flash(f'Новый урок создан и начат!', 'success')

    return redirect(url_for('students.student_profile', student_id=student_id))
