"""Optional workspace reminder windows, using the existing notification preferences and outbox."""
from __future__ import annotations

import os
from datetime import timedelta
from urllib.parse import urlencode

from app.models import Assignment, Lesson, Student, Submission, TelegramDelivery, User, db
from core.db_models import UserNotificationPreference
from app.auth.rbac_utils import has_permission
from app.telegram.application import available_contexts
from app.telegram.family_access import parent_students
from app.telegram.registry import NotificationTypeRegistry, WORKSPACE_REMINDER_KINDS
from app.telegram.sessions import ecosystem_enabled
from app.telegram.user_notify import is_notification_enabled_for_user
from app.utils.datetime_utc import coerce_to_utc, effective_timezone_name
from app.utils.timezone import format_utc_iso_z, format_zoned_datetime, utc_now


def reminder_allowed(user_id, kind, meta, *, now=None):
    """Recheck membership, preferences and the exact scheduled object before delivery."""
    from app.telegram import sandbox_scope
    if not ecosystem_enabled() or kind not in WORKSPACE_REMINDER_KINDS:
        return False
    user = db.session.get(User, user_id)
    role = meta.get('recipient_role')
    if not user or not user.is_active or role not in available_contexts(user):
        return False
    if sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user_id):
        return False
    pref_role = 'teacher' if role == 'tutor' else role
    definition = NotificationTypeRegistry.get(kind)
    if not definition or pref_role not in definition.supported_roles:
        return False
    if kind == 'personal_task_due':
        from app.timespace.flags import personal_domain_enabled
        from app.timespace.models import PersonalTask
        if not personal_domain_enabled() or role not in {'student', 'teacher', 'tutor'}:
            return False
        task = PersonalTask.query.filter_by(id=meta.get('task_id'), owner_user_id=user.id,
                                            status='active', deleted_at=None, archived_at=None).first()
        return bool(task and task.deadline_at and format_utc_iso_z(task.deadline_at) == meta.get('deadline_at')
                    and is_notification_enabled_for_user(user.id, pref_role, kind))
    master = ('assignment_overdue' if kind == 'assignment_overdue' else
              'assignment_deadline' if kind.startswith('assignment_') else 'lesson_reminder')
    permission = 'assignment.view' if kind.startswith('assignment_') else 'schedule.view'
    if not has_permission(user, permission):
        return False
    if not all(is_notification_enabled_for_user(user.id, pref_role, k) for k in dict.fromkeys((master, kind))):
        return False
    if kind.startswith('assignment_'):
        sub = db.session.get(Submission, meta.get('submission_id')) if meta.get('submission_id') else None
        if sub and sandbox_scope.enabled() and not sandbox_scope.scoped(
                Assignment.query, Assignment).filter_by(assignment_id=sub.assignment_id).first():
            return False
        if kind == 'assignment_overdue':
            deadline = coerce_to_utc(sub.assignment.deadline) if sub and sub.assignment else None
            now = coerce_to_utc(now) if now else utc_now()
            if (not deadline or not deadline <= now < deadline + timedelta(minutes=15)
                    or meta.get('student_id') != sub.student_id or meta.get('assignment_id') != sub.assignment_id):
                return False
        return bool(role == 'student' and sub and sub.student and sub.student.is_active and sub.student.user_id == user.id
                    and sub.status in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED'} and sub.assignment
                    and sub.assignment.is_active and sub.assignment.deadline
                    and format_utc_iso_z(sub.assignment.deadline) == meta.get('deadline_at'))
    lesson = (sandbox_scope.scoped(Lesson.query, Lesson).filter_by(lesson_id=meta['lesson_id']).first()
              if meta.get('lesson_id') else None)
    if not lesson or lesson.status != 'planned' or not lesson.lesson_date:
        return False
    if format_utc_iso_z(lesson.lesson_date) != meta.get('start_at'):
        return False
    student = db.session.get(Student, lesson.student_id) if lesson.student_id else None
    if not student or not student.is_active:
        return False
    if role == 'student':
        return student.user_id == user.id
    if role in {'teacher', 'tutor'}:
        from app.telegram.application import _student_ids_for_context
        return lesson.teacher_id == user.id and student.student_id in _student_ids_for_context(user, 'teacher')
    return role == 'parent' and lesson.student_id in parent_students(user, 'schedule')


def produce_assignment_overdue(now=None):
    """Queue newly overdue work without replaying historical deadlines."""
    if not ecosystem_enabled():
        return 0
    from app.telegram import sandbox_scope
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.v3.ui import get_mini_app_url
    from app.telegram.notifications import _esc

    now = coerce_to_utc(now) if now else utc_now()
    grace = timedelta(minutes=15)
    query = (db.session.query(Submission, Assignment).join(Assignment, Assignment.assignment_id == Submission.assignment_id)
             .filter(Assignment.is_active.is_(True), Assignment.deadline > now - grace, Assignment.deadline <= now,
                     Submission.status.in_(('ASSIGNED', 'IN_PROGRESS', 'RETURNED'))))
    count = 0
    for sub, assignment in sandbox_scope.scoped(query, Assignment).all():
        student = sub.student
        if not student or not student.user_id:
            continue
        deadline = coerce_to_utc(assignment.deadline)
        stamp = format_utc_iso_z(deadline)
        meta = {'recipient_role': 'student', 'submission_id': sub.submission_id,
                'assignment_id': assignment.assignment_id, 'student_id': student.student_id,
                'deadline_at': stamp, 'expires_at': format_utc_iso_z(deadline + grace)}
        if not reminder_allowed(student.user_id, 'assignment_overdue', meta, now=now):
            continue
        key = f'telegram:assignment-overdue:{sub.submission_id}:{stamp}'
        if TelegramDelivery.query.filter_by(dedupe_key=key).first():
            continue
        from app.telegram.notification_templates import render_telegram_notification
        render_meta = {
            **meta,
            'assignment_title': assignment.title or 'Домашнее задание',
            'deadline': deadline,
        }
        text, _ = render_telegram_notification(
            student.user_id,
            'assignment_overdue',
            assignment.title or 'Домашнее задание',
            meta=render_meta,
        )
        url = get_mini_app_url()
        markup = {'inline_keyboard': [[{'text': 'Открыть работу', 'web_app': {'url': url + '?' + urlencode(
            {'context': 'student', 'section': 'homework', 'assignment_id': assignment.assignment_id,
             'submission_id': sub.submission_id, 'student_id': student.student_id})}}]]} if url.startswith('https://') else None
        enqueue_delivery(student.user_id, text,
                         kind='assignment_overdue', dedupe_key=key, meta=meta, reply_markup=markup)
        count += 1
    db.session.commit()
    return count


def produce_personal_task_reminders(now=None):
    """Queue explicitly enabled personal deadlines, with a bounded recovery window."""
    from app.timespace.flags import personal_domain_enabled
    if not ecosystem_enabled() or not personal_domain_enabled():
        return 0
    from app.timespace.models import PersonalTask
    from app.telegram import sandbox_scope
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.v3.ui import get_mini_app_url
    from urllib.parse import urlencode

    now = coerce_to_utc(now) if now else utc_now()
    grace = timedelta(minutes=15)
    preferences = sandbox_scope.scoped(UserNotificationPreference.query.join(
        User, User.id == UserNotificationPreference.user_id), User).filter(
            UserNotificationPreference.event_kind == 'personal_task_due',
            UserNotificationPreference.is_enabled.is_(True), User.is_active.is_(True)).all()
    count = 0
    for pref in preferences:
        user = db.session.get(User, pref.user_id)
        if not user or pref.role not in {'student', 'teacher'}:
            continue
        contexts = available_contexts(user)
        role = 'tutor' if pref.role == 'teacher' and 'tutor' in contexts else pref.role
        if role not in contexts:
            continue
        tasks = PersonalTask.query.filter(PersonalTask.owner_user_id == user.id,
            PersonalTask.status == 'active', PersonalTask.deleted_at.is_(None), PersonalTask.archived_at.is_(None),
            PersonalTask.deadline_at > now - grace, PersonalTask.deadline_at <= now,
            PersonalTask.created_at <= PersonalTask.deadline_at).order_by(PersonalTask.id)
        for task in tasks:
            deadline = format_utc_iso_z(task.deadline_at)
            meta = {'recipient_role': role, 'task_id': task.id, 'deadline_at': deadline,
                    'expires_at': format_utc_iso_z(coerce_to_utc(task.deadline_at) + grace)}
            if not reminder_allowed(user.id, 'personal_task_due', meta):
                continue
            key = f'telegram:personal-task:{task.id}:{deadline}'
            if TelegramDelivery.query.filter_by(dedupe_key=key).first():
                continue
            from app.telegram.notification_templates import render_telegram_notification
            task_title = getattr(task, 'title', None)
            render_meta = {**meta, 'task_title': task_title} if task_title else meta
            text, _ = render_telegram_notification(
                user.id,
                'personal_task_due',
                task_title or 'Личная задача',
                meta=render_meta,
            )
            url = get_mini_app_url()
            markup = {'inline_keyboard': [[{'text': 'Открыть задачу', 'web_app': {'url': url + '?' + urlencode(
                {'section': 'tasks', 'context': role, 'task_id': task.id})}}]]} if url.startswith('https://') else None
            enqueue_delivery(user.id, text, kind='personal_task_due',
                             dedupe_key=key, meta=meta, reply_markup=markup)
            count += 1
    db.session.commit()
    return count


def produce_lesson_reminders(now=None):
    """Queue opted-in 60-minute reminders and teacher/parent 30-minute reminders."""
    if not ecosystem_enabled():
        return 0
    from app.telegram import sandbox_scope
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.v3.ui import get_mini_app_url
    from app.telegram.notifications import _esc
    now = coerce_to_utc(now) if now else utc_now()
    preferences = UserNotificationPreference.query.join(User, User.id == UserNotificationPreference.user_id).filter(
        UserNotificationPreference.event_kind.in_(('lesson_reminder_30', 'lesson_reminder_60')),
        UserNotificationPreference.is_enabled.is_(True))
    preferences = [(p.user_id, p.role, p.event_kind) for p in sandbox_scope.scoped(preferences, User).all()]
    if os.environ.get('TELEGRAM_LESSON_REMINDERS_DISABLED', '').strip().lower() not in {'1', 'true', 'yes', 'on'}:
        # Carry forward the student default for lessons approaching this window.
        existing = set(preferences)
        students_due = (sandbox_scope.scoped(db.session.query(Lesson.student_id), Lesson)
                        .filter(Lesson.status == 'planned', Lesson.lesson_date >= now + timedelta(minutes=25),
                                Lesson.lesson_date <= now + timedelta(minutes=30)).distinct().statement)
        users = (User.query.join(Student, Student.user_id == User.id)
                 .filter(User.is_active.is_(True), Student.is_active.is_(True), Student.student_id.in_(students_due)))
        for user in sandbox_scope.scoped(users, User).all():
            key = (user.id, 'student', 'lesson_reminder_30')
            if (key not in existing and 'student' in available_contexts(user)
                    and is_notification_enabled_for_user(user.id, 'student', key[2])):
                preferences.append(key)
        # Also carry forward default 30-minute reminders for teachers/creators teaching in this window.
        teachers_due = (sandbox_scope.scoped(db.session.query(Lesson.teacher_id), Lesson)
                        .filter(Lesson.status == 'planned', Lesson.teacher_id.isnot(None),
                                Lesson.lesson_date >= now + timedelta(minutes=25),
                                Lesson.lesson_date <= now + timedelta(minutes=30)).distinct().statement)
        teacher_users = User.query.filter(User.is_active.is_(True), User.id.in_(teachers_due))
        for user in sandbox_scope.scoped(teacher_users, User).all():
            key = (user.id, 'teacher', 'lesson_reminder_30')
            ctxs = available_contexts(user)
            if (key not in existing and ('teacher' in ctxs or 'tutor' in ctxs)
                    and is_notification_enabled_for_user(user.id, 'teacher', key[2])):
                preferences.append(key)
    count = 0
    for user_id, role, kind in preferences:
        minutes = 30 if kind == 'lesson_reminder_30' else 60
        if role not in {'student', 'teacher', 'parent'}:
            continue
        user = db.session.get(User, user_id)
        if not user or not user.is_active:
            continue
        contexts = available_contexts(user)
        if role == 'teacher' and 'tutor' in contexts:
            role = 'tutor'
        if role not in contexts:
            continue
        query = sandbox_scope.scoped(Lesson.query, Lesson).filter(Lesson.status == 'planned',
            Lesson.lesson_date >= now + timedelta(minutes=minutes - 5),
            Lesson.lesson_date <= now + timedelta(minutes=minutes))
        if role in {'teacher', 'tutor'}:
            query = query.filter(Lesson.teacher_id == user.id)
        else:
            ids = ([s.student_id for s in Student.query.filter_by(user_id=user.id, is_active=True).all()]
                   if role == 'student' else list(parent_students(user, 'schedule')))
            if not ids:
                continue
            query = query.filter(Lesson.student_id.in_(ids))
        for lesson in query.all():
            start = coerce_to_utc(lesson.lesson_date)
            student = db.session.get(Student, lesson.student_id) if lesson.student_id else None
            if not start or not student or not student.is_active:
                continue
            meta = {'recipient_role': role, 'lesson_id': lesson.lesson_id, 'student_id': student.student_id,
                    'student_user_id': student.user_id, 'family_safe': role == 'parent',
                    'start_at': format_utc_iso_z(start), 'expires_at': format_utc_iso_z(start)}
            if not reminder_allowed(user.id, kind, meta):
                continue
            key = f"telegram:workspace-lesson:{lesson.lesson_id}:{role}:{user.id}:{minutes}:{meta['start_at']}"
            if TelegramDelivery.query.filter_by(dedupe_key=key).first():
                continue
            if role == 'student' and minutes == 30:
                if lesson.tg_reminder_30min_sent:
                    continue
                key = f'telegram:lesson-reminder:{lesson.lesson_id}:{user.id}:{start.isoformat()}'
                if TelegramDelivery.query.filter_by(dedupe_key=key).first():
                    continue
            from app.telegram.notification_templates import render_telegram_notification
            teacher = db.session.get(User, lesson.teacher_id) if getattr(lesson, 'teacher_id', None) else None
            teacher_name = getattr(teacher, 'full_name', None) or getattr(teacher, 'username', None) if teacher else None
            render_meta = {
                **meta,
                'minutes_left': minutes,
                'subject': lesson.topic or 'Занятие',
                'start_time': start,
                'student_name': student.name,
                'teacher_name': teacher_name,
            }
            text, _ = render_telegram_notification(
                user.id,
                kind,
                lesson.topic or 'Занятие',
                meta=render_meta,
            )
            url = get_mini_app_url()
            buttons = []
            if role == 'student' and minutes == 30:
                from app.telegram.lesson_rsvp import rsvp_signature
                signature = rsvp_signature(start)
                buttons.append([{'text': label, 'callback_data': f'lesson_rsvp:{answer}:{lesson.lesson_id}:{signature}'}
                                for answer, label in (('ontime', 'Приду вовремя'), ('late', 'Опоздаю'), ('skip', 'Не приду'))])
            if url.startswith('https://'):
                buttons.append([{'text': 'Открыть расписание', 'web_app': {'url': url + '?' + urlencode(
                    {'section': 'schedule', 'context': role, 'item_id': lesson.lesson_id})}}])
            markup = {'inline_keyboard': buttons} if buttons else None
            enqueue_delivery(user.id, text, kind=kind, dedupe_key=key, meta=meta, reply_markup=markup)
            if role == 'student' and minutes == 30:
                lesson.tg_reminder_30min_sent = True
            count += 1
    db.session.commit()
    return count
