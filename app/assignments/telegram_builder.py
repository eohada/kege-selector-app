"""Teacher assignment selection and creation against the platform task bank."""
from __future__ import annotations

from sqlalchemy import or_

from app.auth.rbac_utils import has_permission
from app.models import Assignment, Student, Tasks, TaskTemplate, User, db
from app.telegram import sandbox_scope
from app.telegram.assignment_access import positive_id
from app.telegram.workspace import WorkspaceError
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import parse_local_to_utc, utc_now


def _allowed(user, task):
    spec = task.answer_spec if task and isinstance(task.answer_spec, dict) else {}
    return bool(task and task.is_active and task.ingest_status == 'ready'
                and task.created_by_id in (None, user.id)
                and (not sandbox_scope.enabled() or sandbox_scope.visible_record(db.session, Tasks, task.task_id))
                and task.bank_category != 'synthetic_adaptive_draft'
                and not spec.get('synthetic_course_skill_binding'))


def _guard(user, role):
    if (role not in {'teacher', 'tutor'} or not has_permission(user, 'assignment.create')
            or (sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user.id))):
        raise WorkspaceError('work_forbidden')


def _templates(user):
    query = TaskTemplate.query.filter(TaskTemplate.is_active.is_(True), TaskTemplate.is_draft.is_(False),
                                      or_(TaskTemplate.created_by.is_(None), TaskTemplate.created_by == user.id))
    if sandbox_scope.enabled():
        query = query.filter(TaskTemplate.created_by.in_(sandbox_scope.users()))
    return query


def selection(user, role, body):
    _guard(user, role)
    mode = body.get('mode')
    if mode == 'template':
        tid = positive_id(body.get('template_id'))
        template = _templates(user).filter(TaskTemplate.template_id == tid).first() if tid else None
        if not template:
            raise WorkspaceError('template_not_found', 404)
        tasks = [row.task for row in sorted(template.template_tasks, key=lambda x: (x.order or 0, x.template_task_id))]
        if not tasks or len(tasks) > 100 or any(not _allowed(user, task) for task in tasks):
            raise WorkspaceError('template_unavailable', 409)
        return {'items': [_task(task) for task in tasks]}
    try:
        page = max(1, min(int(body.get('page') or 1), 200))
    except (ValueError, TypeError):
        raise WorkspaceError('invalid_page', 400)
    term = str(body.get('search') or '').strip()[:80]
    if mode == 'templates':
        query = _templates(user)
        if term:
            query = query.filter(TaskTemplate.name.ilike(f'%{term}%'))
        rows = query.order_by(TaskTemplate.name, TaskTemplate.template_id).offset((page-1)*25).limit(26).all()
        return {'items': [{'id': t.template_id, 'title': t.name} for t in rows[:25]], 'page': page, 'has_more': len(rows)>25}
    if mode != 'bank':
        raise WorkspaceError('invalid_mode', 400)
    query = sandbox_scope.scoped(Tasks.query, Tasks).filter(Tasks.is_active.is_(True), Tasks.ingest_status == 'ready',
                               or_(Tasks.created_by_id.is_(None), Tasks.created_by_id == user.id),
                               or_(Tasks.bank_category.is_(None), Tasks.bank_category != 'synthetic_adaptive_draft'))
    if term:
        query = query.filter(Tasks.content_html.ilike(f'%{term}%'))
    rows = query.order_by(Tasks.task_id.desc()).offset((page-1)*25).limit(26).all()
    return {'items': [_task(t) for t in rows[:25] if _allowed(user, t)], 'page': page, 'has_more': len(rows)>25}


def _task(task):
    from app.assignments.telegram_workflow import plain_html
    return {'id': task.task_id, 'title': f'Задача №{task.task_number}', 'text': plain_html(task.content_html)[:1500]}


def create(user, role, data):
    _guard(user, role)
    from app.telegram.application import _student_ids_for_context
    from app.assignments.creation_service import populate_assignment
    from app.assignments.routes import _expand_tasks_data_for_triplets
    from app.notifications.service import (
        build_task_number_breakdown,
        format_assignment_tasks_summary,
        notify_student_and_parents,
    )
    from app.telegram import deep_links
    title = str(data.get('title') or '').strip()
    description = str(data.get('description') or '').strip()
    if not 1 <= len(title) <= 200 or len(description) > 10000:
        raise WorkspaceError('invalid_assignment', 400)
    try:
        deadline = parse_local_to_utc(str(data.get('date') or ''), str(data.get('time') or ''),
                                      effective_timezone_name(user), fold=data.get('fold'), ambiguous_policy='reject')
    except (ValueError, TypeError) as exc:
        raise WorkspaceError('invalid_local_time', 400) from exc
    if not utc_now() < deadline:
        raise WorkspaceError('invalid_local_time', 400)
    raw_students, raw_tasks = data.get('student_ids'), data.get('tasks')
    if not isinstance(raw_students, list) or not 1 <= len(raw_students) <= 50 or not isinstance(raw_tasks, list) or not 1 <= len(raw_tasks) <= 100:
        raise WorkspaceError('invalid_assignment', 400)
    students = [positive_id(i) for i in raw_students]
    if None in students or len(set(students)) != len(students) or not set(students) <= set(_student_ids_for_context(user, 'teacher')):
        raise WorkspaceError('student_not_found', 404)
    active = {s.student_id: s for s in Student.query.filter(Student.student_id.in_(students), Student.is_active.is_(True)).all()}
    if len(active) != len(students):
        raise WorkspaceError('student_not_found', 404)
    tasks, ids = [], set()
    for row in raw_tasks:
        tid = positive_id(row.get('id')) if isinstance(row, dict) else None
        score = row.get('max_score') if isinstance(row, dict) else None
        if not tid or tid in ids or isinstance(score, bool) or not isinstance(score, int) or not 1 <= score <= 100:
            raise WorkspaceError('invalid_assignment', 400)
        ids.add(tid)
        tasks.append({'task_id': tid, 'max_score': score})
    tasks = _expand_tasks_data_for_triplets(tasks)
    if not tasks or len(tasks) > 100:
        raise WorkspaceError('invalid_assignment', 400)
    for row in tasks:
        if not _allowed(user, db.session.get(Tasks, row['task_id'])):
            raise WorkspaceError('task_not_found', 404)
    from app.task_bank.exposure import assert_tasks_available
    assert_tasks_available(db.session, students, [row['task_id'] for row in tasks])
    assignment = Assignment(title=title, description=description, assignment_type='homework', deadline=deadline,
                            hard_deadline=data.get('hard_deadline') is True, hide_before_start=True,
                            allow_separate_submission=True, created_by_id=user.id, is_active=True)
    db.session.add(assignment)
    db.session.flush()
    populate_assignment(assignment, tasks, students)
    task_ids = [r['task_id'] for r in tasks]
    summary = format_assignment_tasks_summary(task_ids, compact=True)
    task_numbers, unnumbered_count = build_task_number_breakdown(task_ids)
    for sid, student in active.items():
        if student.user_id:
            notify_student_and_parents(
                student,
                kind='assignment_assigned',
                title='Новая домашняя работа',
                body=f'Домашняя работа: {summary}',
                link_url=deep_links.assignment(assignment.assignment_id),
                meta={
                    'assignment_id': assignment.assignment_id,
                    'assignment_title': title,
                    'assignment_type': 'homework',
                    'deadline': deadline.isoformat(),
                    'tasks_count': len(task_ids),
                    'student_id': sid,
                    'student_user_id': student.user_id,
                    'actor_user_id': user.id,
                    'actor_role': 'teacher',
                    'recipient_role': 'student',
                    'task_numbers': task_numbers,
                    'unnumbered_tasks_count': unnumbered_count,
                },
            )
    return {'id': assignment.assignment_id, 'recipients': len(students)}
