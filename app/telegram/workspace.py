"""Role scoped read models for the Telegram workspace."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import String, and_, cast, func, or_

from app.auth.rbac_utils import has_permission
from app.models import Assignment, AuditLog, Lesson, LibraryMaterial, PlatformBugReport, Student, Submission, User, UserNotification, UserRole, db
from app.telegram import application as reads, deep_links
from app.telegram.assignment_access import positive_id
from app.telegram.family_access import parent_students
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_utc_iso_z, local_day_bounds_utc, local_week_bounds_utc, utc_now, utc_to_local_naive


class WorkspaceError(ValueError):
    def __init__(self, code, status=403):
        super().__init__(code)
        self.code, self.status = code, status


_SECTIONS = {
    'teacher': ('schedule', 'students', 'homework', 'review', 'materials', 'finance', 'tasks', 'family_comments', 'notifications', 'settings'),
    'tutor': ('schedule', 'students', 'homework', 'review', 'materials', 'finance', 'tasks', 'family_comments', 'notifications', 'settings'),
    'student': ('schedule', 'homework', 'progress', 'materials', 'finance', 'tasks', 'notifications', 'settings'),
    'parent': ('children', 'schedule', 'homework', 'progress', 'finance', 'family_comments', 'notifications', 'settings'),
    'admin': ('users', 'problems', 'moderation', 'activity', 'metrics', 'notifications', 'settings'),
    'creator': ('metrics', 'users', 'problems', 'moderation', 'activity', 'notifications', 'settings'),
}
_PERMISSIONS = {'schedule': 'schedule.view', 'students': 'assignment.view', 'homework': 'assignment.view',
                'review': 'assignment.grade', 'progress': 'gradebook.view', 'materials': 'theory.view',
                'users': 'user.view_list', 'problems': 'support.view', 'metrics': 'analytics.view',
                'moderation': 'task.manage', 'activity': 'audit.view'}

_SORTS = {
    'schedule': (('date', 'По времени'), ('title', 'По названию')),
    'homework': (('date', 'По сроку'), ('title', 'По названию'), ('status', 'По статусу')),
    'review': (('date', 'По сроку'), ('title', 'По названию'), ('status', 'По статусу')),
    'students': (('name', 'По имени'), ('balance', 'По балансу')),
    'finance': (('name', 'По имени'), ('balance', 'По балансу')),
    'progress': (('date', 'По дате'), ('title', 'По названию'), ('score', 'По результату')),
    'materials': (('date', 'По дате'), ('title', 'По названию')),
    'tasks': (('date', 'По дате'), ('title', 'По названию')),
}


def _ordered(query, body, orders):
    choice = body.get('sort') or next(iter(orders))
    if not isinstance(choice, str) or choice not in orders:
        raise WorkspaceError('invalid_sort', 400)
    return query.order_by(None).order_by(*orders[choice])


def jsonable(value):
    if is_dataclass(value):
        return jsonable(asdict(value))
    if isinstance(value, datetime):
        return format_utc_iso_z(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [jsonable(v) for v in value]
    return value


def sections_for(user, role):
    if not user or not user.is_active or role not in reads.available_contexts(user):
        raise WorkspaceError('invalid_context')
    result = []
    for section in _SECTIONS.get(role, ()):
        if section == 'family_comments' and role in {'teacher', 'tutor'} and not has_permission(user, 'assignment.grade'):
            continue
        if section == 'family_comments' and role == 'parent' and not has_permission(user, 'assignment.view'):
            continue
        if section in _PERMISSIONS and not has_permission(user, _PERMISSIONS[section]):
            continue
        if section == 'tasks':
            from app.timespace.flags import personal_domain_enabled
            if not personal_domain_enabled():
                continue
        result.append(section)
        if section == 'notifications':
            result.append('delivery_history')
    result.append('support')
    return result


def _scope(user, role, area, requested_child=None):
    if role == 'parent':
        ids = list(parent_students(user, area))
        if requested_child is not None:
            child = positive_id(requested_child)
            if child not in ids:
                raise WorkspaceError('child_not_found', 404)
            return [child]
        return ids
    return reads._student_ids_for_context(user, 'teacher' if role in {'teacher', 'tutor'} else 'student')


def _page(query, body, serializer):
    try:
        page = max(1, min(int(body.get('page') or 1), 200))
        size = max(1, min(int(body.get('page_size') or 25), 25))
    except (ValueError, TypeError):
        raise WorkspaceError('invalid_page', 400)
    rows = query.offset((page - 1) * size).limit(size + 1).all()
    return {'items': [serializer(row) for row in rows[:size]], 'page': page, 'has_more': len(rows) > size}


def _item(id, title, subtitle='', badge='', **extra):
    return {'id': int(id), 'title': title or 'Без названия', 'subtitle': subtitle or '', 'badge': badge or '', **extra}


def material_query(user, role):
    from app.telegram import sandbox_scope
    query = sandbox_scope.scoped(LibraryMaterial.query, LibraryMaterial)
    if role in {'teacher', 'tutor'}:
        return query.filter(LibraryMaterial.teacher_id == user.id)
    return query.filter(LibraryMaterial.is_visible_to_students.is_(True))


def _material_item(material):
    labels = {'materials': 'Материал', 'theory': 'Теория', 'lesson_templates': 'Шаблон урока'}
    teacher = material.teacher
    return _item(material.id, material.title, material.description, labels.get(material.category, 'Материал'),
                 download=True, teacher_name=(teacher.full_name or teacher.username) if teacher else None,
                 created_at=format_utc_iso_z(material.created_at, legacy_fallback_tz='Europe/Moscow')
                 if material.created_at else None)


def _personal_task_item(task):
    return _item(task.id, task.title, task.description, task.status, revision=task.revision,
                 priority=task.priority, planned_on=task.planned_on.isoformat() if task.planned_on else None,
                 deadline=format_utc_iso_z(task.deadline_at, assume_utc_if_naive=False,
                     legacy_fallback_tz='UTC') if task.deadline_at else None)


def _teacher_student_filter(ids, role, body):
    raw = body.get('student_id')
    if raw is None:
        return ids
    sid = positive_id(raw)
    if role not in {'teacher', 'tutor'} or sid not in ids:
        raise WorkspaceError('student_not_found', 404)
    return [sid]


def _schedule(user, role, body, term):
    from app.telegram import sandbox_scope
    ids = _scope(user, role, 'schedule', body.get('child_id'))
    ids = _teacher_student_filter(ids, role, body)
    query = sandbox_scope.scoped(Lesson.query, Lesson).filter(Lesson.lesson_date.isnot(None))
    if role in {'teacher', 'tutor'}:
        from app.schedule.ownership_service import get_active_tutor_ids_for_student
        legacy_ids = [s.student_id for s in Student.query.filter(Student.student_id.in_(ids)).all()
                      if get_active_tutor_ids_for_student(s) == {user.id}]
        query = query.filter(Lesson.student_id.in_(ids), or_(Lesson.teacher_id == user.id,
                                 (Lesson.teacher_id.is_(None)) & Lesson.student_id.in_(legacy_ids)))
    else:
        query = query.filter(Lesson.student_id.in_(ids))
    zone = effective_timezone_name(user)
    today = utc_now().astimezone(ZoneInfo(zone)).date()
    period = body.get('period', 'week')
    attendance = None
    if period == 'history':
        left, _ = local_day_bounds_utc(today - timedelta(days=29), zone)
        counts = dict(query.filter(Lesson.lesson_date >= left, Lesson.lesson_date < utc_now())
                      .with_entities(Lesson.status, func.count(Lesson.lesson_id)).group_by(Lesson.status).all())
        attendance = {'days': 30, 'completed': counts.get('completed', 0), 'missed': counts.get('missed', 0),
                      'cancelled': counts.get('cancelled', 0) + counts.get('canceled_student', 0),
                      'unconfirmed': counts.get('planned', 0) + counts.get('in_progress', 0)}
    if period == 'day':
        try:
            selected = date.fromisoformat(body.get('day', ''))
            if not date(1900, 1, 1) <= selected <= date(2100, 12, 31):
                raise ValueError
        except (ValueError, TypeError):
            raise WorkspaceError('invalid_period', 400) from None
        start, end = local_day_bounds_utc(selected, zone)
    elif period == 'today':
        start, end = local_day_bounds_utc(today, zone)
    elif period == 'tomorrow':
        start, end = local_day_bounds_utc(today + timedelta(days=1), zone)
    elif period == 'week':
        start, end = local_week_bounds_utc(today, zone)
    elif period == 'history':
        start, end = None, utc_now()
    elif period == 'upcoming':
        start, end = utc_now(), None
    else:
        raise WorkspaceError('invalid_period', 400)
    if start:
        query = query.filter(Lesson.lesson_date >= start)
    if end:
        query = query.filter(Lesson.lesson_date < end)
    if term:
        query = query.filter(Lesson.topic.ilike(f'%{term}%'))
    if body.get('count_only'):
        return {'count': query.filter(Lesson.status.notin_(('cancelled', 'canceled_student'))).count()}
    query = _ordered(query, body, {
        'date': (Lesson.lesson_date.desc() if period == 'history' else Lesson.lesson_date.asc(), Lesson.lesson_id),
        'title': (func.lower(Lesson.topic).asc().nullslast(), Lesson.lesson_id),
    })
    def serialize(row):
        student = db.session.get(Student, row.student_id) if row.student_id else None
        teacher = db.session.get(User, row.teacher_id) if row.teacher_id else None
        name = student.name if student and role in {'teacher', 'tutor'} else (teacher.full_name or teacher.username) if teacher else row.subject
        editable = False
        if role in {'teacher', 'tutor'}:
            from app.schedule.telegram_commands import can_edit
            editable = can_edit(user, row) and row.status in {'planned', 'in_progress'}
        return _item(row.lesson_id, row.topic or 'Занятие', name or 'Урок', row.status,
                     starts_at=format_utc_iso_z(row.lesson_date), duration=int(row.duration or 60),
                     subject=row.subject, participant=name,
                     can_edit=editable,
                     url=deep_links.lesson(row.lesson_id) if role != 'parent' and row.status != 'cancelled' else None)
    result = _page(query, body, serialize)
    if attendance is not None:
        result['attendance'] = attendance
    if role in {'teacher', 'tutor'}:
        result['can_create'] = has_permission(user, 'lesson.create')
    return result


def _homework(user, role, body, term, review=False):
    from app.telegram import sandbox_scope
    if review:
        ids = _teacher_student_filter(_scope(user, role, 'learning'), role, body)
        query = reads._build_teacher_review_query(user, ids)
    else:
        query = db.session.query(Submission, Student, Assignment).join(
            Student, Submission.student_id == Student.student_id
        ).join(Assignment, Submission.assignment_id == Assignment.assignment_id).filter(Assignment.is_active.is_(True))
        if role in {'teacher', 'tutor'}:
            ids = _teacher_student_filter(_scope(user, role, 'learning'), role, body)
            query = query.filter(Submission.student_id.in_(ids), or_(
                Assignment.created_by_id == user.id,
                db.session.query(Lesson.lesson_id).filter(Lesson.lesson_id == Assignment.lesson_id,
                                                         Lesson.teacher_id == user.id).exists()))
        else:
            query = query.filter(Submission.student_id.in_(_scope(user, role, 'learning', body.get('child_id'))))
    query = sandbox_scope.scoped(query, Assignment)
    if term:
        query = query.filter(Assignment.title.ilike(f'%{term}%'))
    status = body.get('status') or 'all'
    if status != 'all':
        groups = {'active': ('ASSIGNED', 'IN_PROGRESS', 'RETURNED'),
                  'review_pending': ('SUBMITTED', 'IN_REVIEW', 'NEEDS_MANUAL_REVIEW'),
                  'finished': ('GRADED', 'CHECKED', 'COMPLETED')}
        allowed = {'ASSIGNED', 'IN_PROGRESS', 'SUBMITTED', 'IN_REVIEW', 'NEEDS_MANUAL_REVIEW',
                   'RETURNED', 'GRADED', 'CHECKED', 'COMPLETED'}
        if not isinstance(status, str) or status not in allowed | groups.keys():
            raise WorkspaceError('invalid_status', 400)
        query = query.filter(Submission.status.in_(groups.get(status, (status,))))
    if body.get('count_only'):
        return {'count': query.count()}
    query = _ordered(query, body, {
        'date': (Assignment.deadline.asc().nullslast(), Submission.submission_id),
        'title': (func.lower(Assignment.title).asc(), Submission.submission_id),
        'status': (Submission.status.asc().nullslast(), Assignment.deadline.asc().nullslast(), Submission.submission_id),
    })

    def serialize(row):
        sub, student, assignment = row
        teacher = db.session.get(User, assignment.created_by_id) if role in {'student', 'parent'} and assignment.created_by_id else None
        participant = student.name if role in {'teacher', 'tutor'} else (teacher.full_name or teacher.username) if teacher else 'Преподаватель'
        return _item(assignment.assignment_id, assignment.title, participant,
                     sub.status, submission_id=sub.submission_id, student_id=student.student_id,
                     deadline=format_utc_iso_z(assignment.deadline) if assignment.deadline else None,
                     percentage=sub.percentage if sub.results_published_at else None)
    result = _page(query, body, serialize)
    if result['items']:
        from app.models import Answer, AssignmentTask
        assignment_ids = {i['id'] for i in result['items']}
        submission_ids = {i['submission_id'] for i in result['items']}
        totals = dict(db.session.query(AssignmentTask.assignment_id, func.count(AssignmentTask.assignment_task_id))
                      .filter(AssignmentTask.assignment_id.in_(assignment_ids)).group_by(AssignmentTask.assignment_id).all())
        answered = {}
        for answer in Answer.query.filter(Answer.submission_id.in_(submission_ids)).all():
            if (answer.value and answer.value.strip()) or answer.files:
                answered.setdefault(answer.submission_id, set()).add(answer.assignment_task_id)
        for item in result['items']:
            item['total_tasks'] = totals.get(item['id'], 0)
            item['completed_tasks'] = len(answered.get(item['submission_id'], ()))
        subjects = dict(db.session.query(Assignment.assignment_id, Lesson.subject)
                        .join(Lesson, Assignment.lesson_id == Lesson.lesson_id)
                        .filter(Assignment.assignment_id.in_(assignment_ids)).all())
        for item in result['items']:
            item['subject'] = subjects.get(item['id'])
    if not review and role in {'teacher', 'tutor'}:
        result['can_create'] = has_permission(user, 'assignment.create')
    return result


def product_metrics(user, days=30):
    from app.telegram import sandbox_scope
    if not has_permission(user, 'analytics.view'):
        raise WorkspaceError('metrics_forbidden')
    try:
        days = int(days)
    except (TypeError, ValueError):
        raise WorkspaceError('invalid_period', 400)
    if days not in {1, 7, 30, 90}:
        raise WorkspaceError('invalid_period', 400)
    end = utc_now()
    start, previous = end - timedelta(days=days), end - timedelta(days=days * 2)

    def _real_users_query():
        from app.auth.registration_approval import PENDING_MARKER
        q = sandbox_scope.scoped(User.query, User)
        q = q.filter(
            or_(User.custom_status.is_(None), User.custom_status != PENDING_MARKER),
            ~User.username.ilike('qa_pool_%'),
            ~User.username.ilike('rqa_%'),
            ~User.username.ilike('demo_%'),
        )
        if hasattr(User, 'is_qa_pool'):
            q = q.filter(or_(User.is_qa_pool.is_(None), User.is_qa_pool.is_(False)))
        if hasattr(User, 'is_demo_user'):
            q = q.filter(or_(User.is_demo_user.is_(None), User.is_demo_user.is_(False)))
        return q

    def counts(left, right):
        logins = _login_users(left, right)
        return {
            'registrations': _real_users_query().filter(User.created_at >= left, User.created_at < right).count(),
            'completed_lessons': sandbox_scope.scoped(Lesson.query, Lesson).filter(
                Lesson.lesson_date >= left, Lesson.lesson_date < right, Lesson.status == 'completed').count(),
            'assignments': sandbox_scope.scoped(Assignment.query, Assignment).filter(
                Assignment.created_at >= left, Assignment.created_at < right).count(),
            'recorded_login_users': logins.count(),
            'teaching_users': sandbox_scope.scoped(db.session.query(func.count(func.distinct(Lesson.teacher_id))), Lesson).filter(
                Lesson.lesson_date >= left, Lesson.lesson_date < right, Lesson.status == 'completed').scalar(),
        }
    current_logins, previous_logins = _login_users(start, end).subquery(), _login_users(previous, start).subquery()
    cohort = db.session.query(previous_logins.c.user_id).count()
    returning = db.session.query(previous_logins.c.user_id).join(current_logins,
        current_logins.c.user_id == previous_logins.c.user_id).count()
    result = {'days': days, 'current': counts(start, end), 'previous': counts(previous, start),
            'login_return': {'returning': returning, 'previous_users': cohort},
            'active_students': sandbox_scope.scoped(Student.query, Student).filter_by(is_active=True).count(),
            'active_teachers': sandbox_scope.scoped(User.query, User).filter(User.is_active.is_(True), or_(User.role.in_(('teacher', 'tutor')),
                User.user_roles.any(role='teacher'), User.user_roles.any(role='tutor'))).count(),
            'scheduled_lessons': sandbox_scope.scoped(Lesson.query, Lesson).filter(
                Lesson.lesson_date >= end, Lesson.status == 'planned').count()}
    if has_permission(user, 'support.view'):
        result['open_support'] = sandbox_scope.scoped(PlatformBugReport.query, PlatformBugReport).filter(
            PlatformBugReport.status.in_(('new', 'in_progress'))).count()
    return result


def _login_users(left, right):
    from app.telegram import sandbox_scope
    # AuditLog.timestamp is a legacy Moscow wall clock column.
    query = db.session.query(AuditLog.entity_id.label('user_id')).filter(
        AuditLog.action == 'login', AuditLog.entity == 'User', AuditLog.status == 'success',
        AuditLog.entity_id.isnot(None), AuditLog.timestamp >= utc_to_local_naive(left, 'Europe/Moscow'),
        AuditLog.timestamp < utc_to_local_naive(right, 'Europe/Moscow'))
    return (query.filter(AuditLog.entity_id.in_(sandbox_scope.users())) if sandbox_scope.enabled() else query).distinct()


def metrics_breakdown(user, metric, days):
    from app.telegram import sandbox_scope
    if not has_permission(user, 'analytics.view'):
        raise WorkspaceError('metrics_forbidden')
    if days not in (7, 30, 90):
        raise WorkspaceError('invalid_period', 400)
    sources = {'registrations': (User, User.created_at), 'completed_lessons': (Lesson, Lesson.lesson_date),
               'assignments': (Assignment, Assignment.created_at)}
    if not isinstance(metric, str) or metric not in sources:
        raise WorkspaceError('invalid_metric', 400)
    model, column = sources[metric]
    end = utc_now()
    day = func.date(func.timezone('UTC', column)) if db.session.get_bind().dialect.name == 'postgresql' else func.date(column)
    query = db.session.query(day, func.count()).select_from(model).filter(column >= end - timedelta(days=days), column < end)
    query = sandbox_scope.scoped(query, model)
    if metric == 'completed_lessons':
        query = query.filter(Lesson.status == 'completed')
    return {'days': [{'date': str(day), 'count': count} for day, count in query.group_by(day).order_by(day).all()]}


def _notification_query(user, role):
    query = UserNotification.query.filter_by(user_id=user.id)
    if role == 'parent':
        from app.telegram.registry import NotificationTypeRegistry
        from app.telegram.family_access import parent_event_kinds
        permitted = []
        student_user = cast(UserNotification.meta['student_user_id'].as_string(), String)
        student_id = cast(UserNotification.meta['student_id'].as_string(), String)
        for area in ('schedule', 'learning', 'finance'):
            ids = list(parent_students(user, area))
            user_ids = [str(s.user_id) for s in Student.query.filter(Student.student_id.in_(ids)).all() if s.user_id]
            ids = [str(sid) for sid in ids]
            kinds = NotificationTypeRegistry.kinds_in(parent_event_kinds(area))
            permitted.append(and_(UserNotification.kind.in_(kinds),
                or_(student_user.in_(user_ids), student_user.is_(None)),
                or_(student_id.in_(ids), student_id.is_(None)),
                or_(student_user.in_(user_ids), student_id.in_(ids))))
        return query.filter(or_(*permitted))
    role_names = ('teacher', 'tutor') if role in {'teacher', 'tutor'} else (role,)
    recipient = UserNotification.meta['recipient_role'].as_string()
    return query.filter(or_(recipient.is_(None), recipient.in_(role_names)))


def _delivery_history(user, role, body):
    from app.models import TelegramDelivery
    from app.telegram.registry import NotificationTypeRegistry
    from app.telegram.family_access import parent_event_kinds
    from app.utils.timezone import format_viewer_dt

    roles = ('teacher', 'tutor') if role in {'teacher', 'tutor'} else (role,)
    meta = TelegramDelivery.payload['meta']
    recipient = meta['recipient_role'].as_string()
    visible_notifications = _notification_query(user, role).with_entities(UserNotification.notification_id).statement
    linked = TelegramDelivery.notification_id.in_(visible_notifications)
    standalone = recipient.in_(roles)
    if role == 'parent':
        student_id = cast(meta['student_id'].as_string(), String)
        student_user_id = cast(meta['student_user_id'].as_string(), String)
        areas = []
        for area in ('schedule', 'learning', 'finance'):
            ids = list(parent_students(user, area))
            user_ids = [str(s.user_id) for s in Student.query.filter(Student.student_id.in_(ids)).all() if s.user_id]
            ids = [str(sid) for sid in ids]
            kinds = NotificationTypeRegistry.kinds_in(parent_event_kinds(area))
            areas.append(and_(TelegramDelivery.kind.in_(kinds),
                or_(student_id.is_(None), student_id.in_(ids)),
                or_(student_user_id.is_(None), student_user_id.in_(user_ids)),
                or_(student_id.in_(ids), student_user_id.in_(user_ids))))
        standalone = and_(standalone, or_(TelegramDelivery.kind == 'workspace_digest', *areas))
    query = TelegramDelivery.query.filter(TelegramDelivery.user_id == user.id,
        or_(and_(linked, or_(recipient.is_(None), recipient.in_(roles))),
            and_(TelegramDelivery.notification_id.is_(None), standalone)))
    term = str(body.get('search') or '').strip().casefold()[:80]
    if term:
        kinds = [entry.kind for entry in NotificationTypeRegistry.list_all() if term in entry.title.casefold()]
        query = query.filter(TelegramDelivery.kind.in_(NotificationTypeRegistry.kinds_in(kinds)))
    labels = {'pending': 'В очереди', 'processing': 'Отправляется', 'retry': 'Повторная попытка',
              'sent': 'Отправлено', 'failed': 'Не доставлено', 'cancelled': 'Отменено', 'simulated': 'Проверка без отправки'}
    def item(row):
        definition = NotificationTypeRegistry.get(row.kind)
        moment = row.sent_at or row.last_attempt_at or row.created_at
        label = 'Отправлено' if row.status == 'sent' and row.sent_at else 'Последняя попытка' if row.last_attempt_at else 'Создано'
        stamp = label + ' ' + format_viewer_dt(moment, effective_timezone_name(user)) if moment else ''
        return _item(row.delivery_id, definition.title if definition else 'Уведомление',
                     stamp + ' · попыток: ' + str(row.attempt_count or 0), labels.get(row.status, 'Другой статус'))
    return _page(query.order_by(TelegramDelivery.created_at.desc(), TelegramDelivery.delivery_id.desc()), body, item)


def workspace_read(user, role, section, body):
    sections = sections_for(user, role)
    term = str(body.get('search') or '').strip()[:80]
    if section == 'support_detail':
        from app.telegram.support import own_detail
        return own_detail(user, body.get('id'))
    if section == 'finance_history':
        if 'finance' not in sections:
            raise WorkspaceError('section_forbidden')
        from app.telegram.entity_details import _student
        from app.telegram.finance import finance_history
        student = _student(user, role, body.get('student_id'), 'finance')
        return finance_history(user, role, student, body.get('kind', 'lessons'), body.get('days', 30), body.get('page', 1))
    if section == 'notification_detail':
        if 'notifications' not in sections:
            raise WorkspaceError('section_forbidden')
        nid = positive_id(body.get('id'))
        row = _notification_query(user, role).filter_by(notification_id=nid).first() if nid else None
        if not row:
            raise WorkspaceError('notification_not_found', 404)
        from app.telegram.notification_templates import workspace_notification_target
        target = workspace_notification_target(user.id, role, row.kind, row.meta)
        return {'id': nid, 'target': target if target and target['section'] in sections else None}
    if section == 'metrics_detail':
        if 'metrics' not in sections:
            raise WorkspaceError('section_forbidden')
        return metrics_breakdown(user, body.get('metric'), body.get('days', 30))
    if section == 'work_detail':
        if not {'homework', 'review'}.intersection(sections):
            raise WorkspaceError('section_forbidden')
        from app.assignments.telegram_workflow import detail
        result = detail(user, role, body)
        aid = result.get('assignment_id') or positive_id(body.get('assignment_id'))
        if aid and not result.get('open_url'):
            try:
                from app.telegram import deep_links
                link_fn = getattr(deep_links, 'assignment', None) or getattr(deep_links, 'homework', None)
                link = link_fn(aid) if callable(link_fn) else None
                if not link:
                    from app.telegram.config import APP_URL
                    base = (APP_URL or '').strip().rstrip('/')
                    if base:
                        link = f'{base}/homework/{aid}'
                if link:
                    result['open_url'] = link
                    result.setdefault('url', link)
            except Exception:
                pass
        return result
    if section == 'task_detail':
        if 'tasks' not in sections:
            raise WorkspaceError('section_forbidden')
        from app.timespace.models import PersonalTask
        task_id = positive_id(body.get('id'))
        task = PersonalTask.query.filter_by(id=task_id, owner_user_id=user.id, deleted_at=None).first() if task_id else None
        if not task:
            raise WorkspaceError('Задача не найдена.', 404)
        return _personal_task_item(task)
    if section == 'material_detail':
        if 'materials' not in sections:
            raise WorkspaceError('section_forbidden')
        material_id = positive_id(body.get('id'))
        material = material_query(user, role).filter_by(id=material_id).first() if material_id else None
        if not material:
            raise WorkspaceError('material_not_found', 404)
        return _material_item(material)
    if section == 'operation_detail':
        from app.telegram.operations import moderation_detail, support_detail
        kind = body.get('kind')
        if kind == 'problems' and kind in sections:
            return support_detail(user, role, body.get('id'))
        if kind == 'moderation' and kind in sections:
            return moderation_detail(user, role, body.get('id'))
        raise WorkspaceError('section_forbidden')
    if section == 'entity_detail':
        from app.telegram.entity_details import (activity_detail, admin_user_detail, lesson_detail, student_detail)
        kind, raw = body.get('kind'), body.get('id')
        if kind not in sections:
            raise WorkspaceError('section_forbidden')
        if kind in {'students', 'finance'}:
            area = 'finance' if kind == 'finance' else 'learning'
            return student_detail(user, role, raw, area)
        if kind == 'schedule':
            return lesson_detail(user, role, raw)
        if kind == 'users' and role in {'admin', 'creator'}:
            return admin_user_detail(user, raw)
        if kind == 'activity' and role in {'admin', 'creator'}:
            return activity_detail(user, raw)
        raise WorkspaceError('section_forbidden')
    if section == 'home':
        view = reads.build_today_view(user, role, all_children=True)
        visible_sections = [s for s in sections if s != 'delivery_history' or role in {'teacher', 'tutor', 'admin', 'creator'}]
        result = {'sections': visible_sections, 'context': role, 'timezone': effective_timezone_name(user),
                  'name': view.display_name, 'today': jsonable(view),
                  'contexts': reads.available_contexts(user)}
        if role == 'parent':
            for lesson in result['today']['lessons']:
                for key in ('lesson_url', 'deep_link', 'room_available'):
                    lesson.pop(key, None)
            for work in result['today']['assignments'] + result['today']['urgent_assignments']:
                work.pop('url', None)
                work.pop('deep_link', None)
            if result['today']['recently_graded']:
                result['today']['recently_graded'].pop('url', None)
                result['today']['recently_graded'].pop('deep_link', None)
        if role in {'admin', 'creator'} and has_permission(user, 'analytics.view'):
            result['metrics'] = product_metrics(user)
        children = reads.build_parent_children(user, limit=50) if role == 'parent' else ()
        if role == 'parent':
            result['children'] = [_item(c.student_id, c.name, c.access_level, c.access_level) for c in children]
        from app.telegram.dashboard import build_dashboard
        result['dashboard'] = build_dashboard(user, role, result, children, body.get('child_id'))
        return result
    if section not in sections:
        raise WorkspaceError('section_forbidden')
    if section == 'family_comments':
        from app.family_comments import CommentError, list_comments
        try:
            page = max(1, min(int(body.get('page') or 1), 200))
            size = max(1, min(int(body.get('page_size') or 25), 25))
        except (ValueError, TypeError):
            raise WorkspaceError('invalid_page', 400)
        start = (page - 1) * size
        try:
            comments = list_comments(user, role, body.get('child_id') if role == 'parent' else body.get('student_id'),
                                     search=term, offset=start, limit=size + 1)
        except CommentError as exc:
            raise WorkspaceError(exc.code, exc.status) from exc
        return {'items': [_item(c['id'], c['student_name'], c['body'], 'Отозван' if c['revoked'] else '',
                                student_id=c['student_id'], can_revoke=role in {'teacher', 'tutor'} and not c['revoked'])
                          for c in comments[:size]], 'page': page, 'has_more': len(comments) > size}
    if section == 'schedule':
        if body.get('mode') == 'availability':
            if role not in {'teacher', 'tutor'}:
                raise WorkspaceError('section_forbidden')
            from app.schedule.telegram_commands import free_slots
            result = {'slots': free_slots(user, body)}
        elif body.get('mode') == 'directions':
            if role not in {'teacher', 'tutor'} or not has_permission(user, 'lesson.create'):
                raise WorkspaceError('section_forbidden')
            from app.schedule.telegram_commands import student_directions
            result = {'directions': student_directions(user, body.get('student_id'))}
        else:
            result = _schedule(user, role, body, term)
    elif section in {'homework', 'review'}:
        if section == 'homework' and body.get('mode') in {'bank', 'templates', 'template'}:
            from app.assignments.telegram_builder import selection
            result = selection(user, role, body)
        else:
            result = _homework(user, role, body, term, review=section == 'review')
    elif section == 'students':
        ids = _scope(user, role, 'learning')
        query = Student.query.filter(Student.student_id.in_(ids), Student.is_active.is_(True))
        if term:
            query = query.filter(Student.name.ilike(f'%{term}%'))
        result = _page(_ordered(query, body, {
            'name': (func.lower(Student.name), Student.student_id),
            'balance': (Student.lessons_balance.asc().nullslast(), Student.student_id),
        }), body,
                       lambda s: _item(s.student_id, s.name, s.category or 'Ученик', balance=s.lessons_balance,
                                       url=deep_links.student(s.student_id)))
        if role in {'teacher', 'tutor'} and result['items']:
            cards = {c['student_id']: c for c in reads.build_teacher_students(
                user, selected_ids=[i['id'] for i in result['items']], limit=25)}
            for item in result['items']:
                card = cards.get(item['id'])
                if card:
                    item.update({k: card[k] for k in ('next_lesson_topic', 'next_lesson_date',
                        'active_assignments', 'in_review', 'overdue_assignments')})
    elif section == 'children':
        ids = parent_students(user)
        query = Student.query.filter(Student.student_id.in_(ids))
        if term:
            query = query.filter(Student.name.ilike(f'%{term}%'))
        result = _page(query.order_by(Student.name), body,
                       lambda s: _item(s.student_id, s.name, 'Подтверждённая связь', ids[s.student_id]))
    elif section == 'finance':
        ids = _scope(user, role, 'finance', body.get('child_id'))
        query = Student.query.filter(Student.student_id.in_(ids))
        if term:
            query = query.filter(Student.name.ilike(f'%{term}%'))
        result = _page(_ordered(query, body, {
            'name': (func.lower(Student.name), Student.student_id),
            'balance': (Student.lessons_balance.asc().nullslast(), Student.student_id),
        }), body, lambda s: _item(
            s.student_id, s.name, 'Баланс занятий', f'{s.lessons_balance} занятий' if s.lessons_balance is not None else 'Нет данных'))
    elif section == 'progress':
        from app.telegram import sandbox_scope
        ids = _scope(user, role, 'learning', body.get('child_id'))
        query = sandbox_scope.scoped(db.session.query(Submission, Assignment).join(Assignment), Assignment).filter(
            Submission.student_id.in_(ids), Submission.results_published_at.isnot(None), Submission.percentage.isnot(None))
        if term:
            query = query.filter(Assignment.title.ilike(f'%{term}%'))
        result = _page(_ordered(query, body, {
            'date': (Submission.graded_at.desc().nullslast(), Submission.submission_id),
            'title': (func.lower(Assignment.title), Submission.submission_id),
            'score': (Submission.percentage.desc().nullslast(), Submission.submission_id),
        }), body,
            lambda r: _item(r[0].submission_id, r[1].title, 'Опубликованный результат', f'{r[0].percentage:g}%',
                            assignment_id=r[1].assignment_id, submission_id=r[0].submission_id, student_id=r[0].student_id,
                            graded_at=format_utc_iso_z(r[0].graded_at) if r[0].graded_at else None))
        from app.telegram.learning_insights import progress_summary
        result['summary'] = progress_summary(ids, include_achievements=role == 'student')
    elif section == 'materials':
        query = material_query(user, role)
        if term:
            query = query.filter(LibraryMaterial.title.ilike(f'%{term}%'))
        result = _page(_ordered(query, body, {
            'date': (LibraryMaterial.created_at.desc().nullslast(), LibraryMaterial.id.desc()),
            'title': (func.lower(LibraryMaterial.title), LibraryMaterial.id),
        }), body, _material_item)
    elif section == 'tasks':
        from app.timespace.models import PersonalTask
        query = PersonalTask.query.filter_by(owner_user_id=user.id, deleted_at=None)
        if term:
            query = query.filter(PersonalTask.title.ilike(f'%{term}%'))
        result = _page(_ordered(query, body, {
            'date': (PersonalTask.planned_on.is_(None).desc(), PersonalTask.planned_on, PersonalTask.id),
            'title': (func.lower(PersonalTask.title), PersonalTask.id),
        }), body, _personal_task_item)
    elif section == 'delivery_history':
        result = _delivery_history(user, role, body)
    elif section == 'notifications':
        query = _notification_query(user, role)
        if term and role != 'parent':
            query = query.filter(UserNotification.title.ilike(f'%{term}%'))
        def notification(n):
            created = format_utc_iso_z(n.created_at, legacy_fallback_tz='Europe/Moscow') if n.created_at else None
            if role == 'parent':
                from app.telegram.registry import NotificationTypeRegistry
                definition = NotificationTypeRegistry.get(n.kind)
                return _item(n.notification_id, definition.title if definition else 'Уведомление',
                             '', 'Прочитано' if n.is_read else 'Новое', read=n.is_read, kind=n.kind, created_at=created)
            return _item(n.notification_id, n.title, n.body, 'Прочитано' if n.is_read else 'Новое',
                         read=n.is_read, kind=n.kind, created_at=created)
        result = _page(query.order_by(UserNotification.created_at.desc(), UserNotification.notification_id.desc()), body,
            notification)
    elif section == 'users':
        from app.telegram import sandbox_scope
        query = sandbox_scope.scoped(User.query, User).filter(User.is_active.is_(True))
        if term:
            query = query.filter(User.username.ilike(f'%{term}%'))
        requested_role = body.get('filter')
        if requested_role in {'student', 'teacher', 'tutor', 'parent', 'admin', 'creator'}:
            roles = ('teacher', 'tutor') if requested_role == 'teacher' else (requested_role,)
            query = query.filter(or_(User.role.in_(roles), User.user_roles.any(UserRole.role.in_(roles))))
        role_labels = {'student': 'Ученик', 'teacher': 'Преподаватель', 'tutor': 'Преподаватель',
                       'parent': 'Родитель', 'admin': 'Администратор', 'creator': 'Создатель'}
        result = _page(query.order_by(User.username, User.id), body,
                       lambda u: _item(u.id, ' '.join(filter(None, (
                           getattr(u.profile, 'first_name', None), getattr(u.profile, 'last_name', None)
                       ))) or u.username, role_labels.get(u.role, 'Пользователь')))
    elif section == 'support':
        from app.telegram.support import own_list
        result = own_list(user, body)
    elif section == 'problems':
        from app.telegram.operations import support_list
        result = support_list(user, role, body)
    elif section == 'moderation':
        from app.telegram.operations import moderation_list
        result = moderation_list(user, role, body)
    elif section == 'activity':
        from app.telegram.operations import activity
        result = activity(user, role, body)
    elif section == 'metrics':
        result = {'metrics': product_metrics(user, body.get('days', 30)), 'items': [], 'page': 1, 'has_more': False}
    elif section == 'settings':
        from app.telegram.digests import preferences as digest_preferences
        from app.telegram.registry import CATEGORY_TITLES, NotificationCategory, NotificationTypeRegistry
        from app.telegram.user_notify import get_user_notification_preference, priority_preferences
        from app.telegram.sessions import list_sessions
        notification_role = 'teacher' if role == 'tutor' else role
        preferences = []
        for definition in NotificationTypeRegistry.list_for_role(notification_role):
            if definition.kind == 'personal_task_due' and 'tasks' not in sections:
                continue
            enabled, _ = get_user_notification_preference(user.id, notification_role, definition.kind)
            preferences.append({'kind': definition.kind, 'title': definition.title, 'category': definition.category,
                                'enabled': enabled, 'editable': definition.allow_opt_out})
        categories = []
        for category in NotificationCategory.ALL:
            editable = [p for p in preferences if p['category'] == category and p['editable']]
            if editable:
                categories.append({'category': category, 'title': CATEGORY_TITLES[category],
                                   'enabled_count': sum(p['enabled'] for p in editable), 'count': len(editable)})
        result = {'preferences': preferences, 'categories': categories, 'priorities': priority_preferences(user.id, notification_role),
                  'sessions': list_sessions(user.id),
                  'digests': digest_preferences(user, role),
                  'delivery': {'enabled': bool(user.profile and user.profile.telegram_notifications_enabled),
                               'quiet_start': user.profile.tg_quiet_hours_start if user.profile else None,
                               'quiet_end': user.profile.tg_quiet_hours_end if user.profile else None}}
    else:
        result = {'items': [], 'page': 1, 'has_more': False}
    if section in _SORTS and not body.get('mode') and 'items' in result:
        result['sort_options'] = [{'value': value, 'label': label} for value, label in _SORTS[section]]
        result['sort'] = body.get('sort') or _SORTS[section][0][0]
    return jsonable(result)


def workspace_command(user, role, action, data):
    sections = sections_for(user, role)
    if action in {'support.create', 'support.followup', 'support.reply'}:
        from app.telegram.command_store import execute_once
        from app.telegram import support
        if action == 'support.reply':
            if 'problems' not in sections:
                raise WorkspaceError('operation_forbidden')
            handler = lambda: support.reply(user, role, data)
        else:
            handler = lambda: (support.create if action == 'support.create' else support.followup)(user, data)
        return execute_once(user, role, action, data, handler)
    if action == 'student.notes.update':
        if role not in {'teacher', 'tutor'} or 'students' not in sections:
            raise WorkspaceError('student_not_found', 404)
        from app.telegram.student_notes import read_notes, update_notes
        from app.telegram.command_store import execute_once
        read_notes(user, role, data.get('student_id'))
        return execute_once(user, role, action, data, lambda: update_notes(user, role, data))
    if action in {'family_comment.publish', 'family_comment.revoke'}:
        if role not in {'teacher', 'tutor'} or 'family_comments' not in sections:
            raise WorkspaceError('comment_forbidden')
        from app.family_comments import CommentError, publish_comment, revoke_comment
        from app.telegram.command_store import execute_once
        def perform_comment():
            try:
                if action == 'family_comment.publish':
                    return publish_comment(user, data.get('student_id'), data.get('body'), data.get('idempotency_key'))
                return revoke_comment(user, data.get('id'))
            except CommentError as exc:
                raise WorkspaceError(exc.code, exc.status) from exc
        return execute_once(user, role, action, data, perform_comment)
    if action == 'notification.category':
        from app.telegram.user_notify import set_category_preference
        if 'settings' not in sections:
            raise WorkspaceError('settings_forbidden')
        category, enabled = data.get('category'), data.get('enabled')
        if not isinstance(category, str) or type(enabled) is not bool:
            raise WorkspaceError('invalid_notification_category', 400)
        try:
            count = set_category_preference(user.id, 'teacher' if role == 'tutor' else role, category, enabled)
        except ValueError as exc:
            raise WorkspaceError('invalid_notification_category', 400) from exc
        return {'category': category, 'enabled': enabled, 'count': count}
    if action == 'notification.priority':
        from app.telegram.registry import OPTIONAL_PRIORITIES
        from app.telegram.user_notify import set_priority_preference
        if 'settings' not in sections:
            raise WorkspaceError('settings_forbidden')
        priority, enabled = data.get('priority'), data.get('enabled')
        if priority not in OPTIONAL_PRIORITIES or type(enabled) is not bool:
            raise WorkspaceError('invalid_priority', 400)
        set_priority_preference(user.id, 'teacher' if role == 'tutor' else role, priority, enabled)
        return {'priority': priority, 'enabled': enabled}
    if action in {'notification.schedule', 'timezone.update'}:
        if 'settings' not in sections or not user.profile:
            raise WorkspaceError('settings_forbidden')
        if action == 'notification.schedule':
            enabled, start, end = (data.get(key) for key in ('enabled', 'quiet_start', 'quiet_end'))
            if type(enabled) is not bool or not (
                (start is None and end is None) or
                (type(start) is int and type(end) is int and 0 <= start < 24 and 0 <= end < 24 and start != end)
            ):
                raise WorkspaceError('invalid_delivery_settings', 400)
            user.profile.telegram_notifications_enabled = enabled
            user.profile.tg_quiet_hours_start, user.profile.tg_quiet_hours_end = start, end
        else:
            if data.get('confirmed') is not True or not isinstance(data.get('timezone'), str) or len(data['timezone']) > 64:
                raise WorkspaceError('invalid_timezone', 400)
            from app.utils.datetime_utc import set_user_timezone
            try:
                set_user_timezone(user, data['timezone'], mode='manual')
            except ValueError as exc:
                raise WorkspaceError('invalid_timezone', 400) from exc
        db.session.commit()
        return {'saved': True}
    if action in {'support.status', 'moderation.review'}:
        from app.telegram.command_store import execute_once
        from app.telegram.operations import update_moderation, update_support
        section = 'problems' if action == 'support.status' else 'moderation'
        if section not in sections:
            raise WorkspaceError('operation_forbidden')
        handler = update_support if action == 'support.status' else update_moderation
        return execute_once(user, role, action, data, lambda: handler(user, role, data))
    if action == 'digest.preference':
        from app.telegram.digests import set_preference
        return set_preference(user, role, data)
    if action == 'work.deadline.update':
        if 'homework' not in sections:
            raise WorkspaceError('work_forbidden')
        from app.assignments.telegram_deadline import target, update
        from app.telegram.command_store import execute_once
        try:
            target(user, role, data.get('id'))
            return execute_once(user, role, action, data, lambda: update(user, role, data))
        except WorkspaceError:
            db.session.rollback()
            raise
    if action == 'work.create':
        if 'homework' not in sections:
            raise WorkspaceError('work_forbidden')
        from app.assignments.telegram_builder import create
        from app.task_bank.exposure import TaskExposureConflict
        from app.telegram.command_store import execute_once
        try:
            return execute_once(user, role, action, data, lambda: create(user, role, data))
        except TaskExposureConflict as exc:
            raise WorkspaceError('task_exposure_conflict', 409) from exc
    if action in {'work.start', 'work.save', 'work.submit'}:
        if 'homework' not in sections:
            raise WorkspaceError('work_forbidden')
        from app.assignments.telegram_workflow import student_action
        return student_action(user, role, action, data)
    if action == 'work.review':
        if 'review' not in sections:
            raise WorkspaceError('work_forbidden')
        from app.assignments.telegram_workflow import review_action
        from app.telegram.command_store import execute_once
        return execute_once(user, role, action, data, lambda: review_action(user, role, data))
    if action in {'lesson.create', 'lesson.reschedule', 'lesson.cancel'}:
        if role not in {'teacher', 'tutor'} or 'schedule' not in sections:
            raise WorkspaceError('lesson_forbidden')
        from app.schedule.telegram_commands import change_lesson, create_lesson
        from app.telegram.command_store import execute_once
        def perform():
            if action == 'lesson.create':
                return create_lesson(user, data)
            return change_lesson(user, data, cancel=action == 'lesson.cancel')
        return execute_once(user, role, action, data, perform)
    if action in {'task.create', 'task.update'}:
        if 'tasks' not in sections:
            raise WorkspaceError('tasks_unavailable')
        from app.timespace.task_service import TaskError, create_personal_task, update_personal_task
        try:
            if action == 'task.create':
                key = data.get('idempotency_key')
                if not isinstance(key, str) or not 16 <= len(key) <= 80:
                    raise WorkspaceError('idempotency_key_required', 400)
                task, replay = create_personal_task(user.id, data, effective_timezone_name(user))
            else:
                task_id = positive_id(data.get('id'))
                if not task_id:
                    raise WorkspaceError('invalid_task_id', 400)
                if data.get('status') in {'completed', 'archived'} and data.get('confirmed') is not True:
                    raise WorkspaceError('confirmation_required', 400)
                task = update_personal_task(user.id, task_id, data)
                replay = False
            db.session.commit()
        except TaskError as exc:
            db.session.rollback()
            raise WorkspaceError(str(exc), exc.status) from exc
        return {'id': task.id, 'revision': task.revision, 'replay': replay}
    if action == 'notification.preference':
        from app.telegram.registry import NotificationTypeRegistry
        from app.telegram.user_notify import set_user_notification_preference
        notification_role = 'teacher' if role == 'tutor' else role
        definition = NotificationTypeRegistry.get(str(data.get('kind') or ''))
        if definition and definition.kind == 'personal_task_due' and 'tasks' not in sections:
            raise WorkspaceError('tasks_unavailable')
        if not definition or definition.status != 'active' or notification_role not in definition.supported_roles:
            raise WorkspaceError('invalid_notification_kind', 400)
        if not definition.allow_opt_out or not isinstance(data.get('enabled'), bool):
            raise WorkspaceError('notification_locked', 403)
        set_user_notification_preference(user.id, notification_role, definition.kind, data['enabled'])
        return {'enabled': data['enabled']}
    if action == 'notification.read':
        nid = positive_id(data.get('id'))
        if 'notifications' not in sections:
            raise WorkspaceError('section_forbidden')
        row = _notification_query(user, role).filter_by(notification_id=nid).first() if nid else None
        if not row:
            raise WorkspaceError('notification_not_found', 404)
        row.is_read = True
        db.session.commit()
        return {'id': nid}
    raise WorkspaceError('unknown_action', 404)
