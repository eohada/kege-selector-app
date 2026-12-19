"""Scoped Telegram adapters for the platform's submission and grading workflows."""
from __future__ import annotations

import hashlib
import json
from html.parser import HTMLParser

from app.models import Student, Submission, db
from app.assignments.answer_drafts import DraftError, owned_submission, save_answers, start_submission
from app.assignments.submission_lifecycle_service import normalize_legacy_status
from app.telegram.assignment_access import authorized_assignment, positive_id
from app.telegram.workspace import WorkspaceError
from app.utils.timezone import format_utc_iso_z

_SIMPLE = {'short_answer', 'long_answer', 'single_choice', 'multiple_choice', 'matching'}


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {'script', 'style'}:
            self.hidden += 1
        if tag in {'br', 'p', 'div', 'li', 'tr'} and not self.hidden:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in {'script', 'style'} and self.hidden:
            self.hidden -= 1
        if tag in {'p', 'div', 'li', 'tr'} and not self.hidden:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def plain_html(raw):
    parser = _Text()
    parser.feed(str(raw or '')[:100_000])
    return ''.join(parser.parts).strip()[:40_000]


def version(submission):
    values = [submission.status, format_utc_iso_z(submission.updated_at)]
    values.extend([a.assignment_task_id, format_utc_iso_z(a.updated_at)]
                  for a in sorted(submission.answers, key=lambda a: a.assignment_task_id))
    return hashlib.sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()


def detail(user, role, data):
    from app.task_workspace.service import _normalize_answer_spec
    from app.telegram import deep_links
    from app.assignments.routes import _can_student_edit_submission_task
    from app.assignments.task_attachments import entries
    result = authorized_assignment(user, data.get('assignment_id'), submission_id=data.get('submission_id'),
                                   student_id=data.get('student_id'), context=role)
    if not result or not result[1]:
        raise WorkspaceError('work_not_found', 404)
    assignment, sub, _ = result
    status = normalize_legacy_status(sub.status)
    teacher = role in {'teacher', 'tutor'}
    student = role == 'student'
    visible = teacher or (student and (status != 'ASSIGNED' or not assignment.hide_before_start))
    published = bool(sub.results_published_at)
    tasks = []
    if visible:
        answers = {a.assignment_task_id: a for a in sub.answers}
        for at in sorted(assignment.tasks, key=lambda x: (x.order_index, x.assignment_task_id)):
            if not at.task:
                continue
            spec = _normalize_answer_spec(at.task)
            ans = answers.get(at.assignment_task_id)
            tasks.append({'id': at.assignment_task_id, 'text': plain_html(at.task.content_html),
                          'type': spec['type'], 'options': spec['options'], 'pairs': spec['pairs'],
                          'max_score': at.max_score, 'value': ans.value if ans else '',
                          'editable': student and _can_student_edit_submission_task(sub, at.assignment_task_id),
                          'score': ans.score if ans and (teacher or published) else None,
                          'comment': ans.teacher_comment if ans and (teacher or published or status == 'RETURNED') else None,
                          'needs_revision': bool(ans and ans.needs_revision),
                          'attachments': entries(at.task),
                          'files': [{'name': f.get('original_name') or f.get('filename'), 'filename': f.get('filename')}
                                    for f in (ans.files if ans and isinstance(ans.files, list) else [])
                                    if isinstance(f, dict) and f.get('filename')]})
    requires_workspace = any(t['type'] not in _SIMPLE for t in tasks)
    from app.assignments.telegram_deadline import can_edit
    return {'id': sub.submission_id, 'assignment_id': assignment.assignment_id, 'title': assignment.title,
            'description': plain_html(assignment.description) if not role == 'parent' else '', 'status': status, 'version': version(sub),
            'deadline': format_utc_iso_z(assignment.deadline), 'tasks': tasks,
            'can_edit_deadline': can_edit(user, role, assignment),
            'can_start': student and status == 'ASSIGNED' and assignment.is_active,
            'can_submit': student and status in {'IN_PROGRESS', 'RETURNED'} and assignment.is_active and not requires_workspace,
            'requires_workspace': requires_workspace,
            'can_review': teacher and status in {'SUBMITTED', 'IN_REVIEW', 'NEEDS_MANUAL_REVIEW', 'GRADED', 'RETURNED'},
            'percentage': sub.percentage if published or teacher else None,
            'feedback': sub.teacher_feedback if teacher or (student and (published or status == 'RETURNED')) else None,
            'web_url': deep_links.submission(sub.submission_id) if not role == 'parent' else None}


def _check_version(sub, data):
    if data.get('version') != version(sub):
        raise WorkspaceError('conflict', 409)


def student_action(user, role, action, data):
    if role != 'student':
        raise WorkspaceError('work_forbidden')
    sid = positive_id(data.get('id'))
    if not sid:
        raise WorkspaceError('work_not_found', 404)
    try:
        sub = owned_submission(user, sid)
        _check_version(sub, data)
        if action == 'work.start':
            start_submission(sub)
        elif action == 'work.save':
            if normalize_legacy_status(sub.status) not in {'IN_PROGRESS', 'RETURNED'}:
                raise WorkspaceError('conflict', 409)
            from app.task_workspace.service import _normalize_answer_spec
            answers = data.get('answers')
            if not isinstance(answers, dict):
                raise WorkspaceError('invalid_answers', 400)
            tasks = {t.assignment_task_id: t for t in sub.assignment.tasks}
            for raw_id, value in answers.items():
                task = tasks.get(positive_id(raw_id))
                if not task or not task.task or _normalize_answer_spec(task.task)['type'] not in _SIMPLE or not isinstance(value, str):
                    raise WorkspaceError('invalid_answers', 400)
                spec = _normalize_answer_spec(task.task)
                options = {o['value'] for o in spec['options']}
                if spec['type'] == 'single_choice' and value and value not in options:
                    raise WorkspaceError('invalid_answers', 400)
                if spec['type'] in {'multiple_choice', 'matching'} and value:
                    try:
                        parsed = json.loads(value)
                        if spec['type'] == 'multiple_choice':
                            valid = isinstance(parsed, list) and all(isinstance(v, str) and v in options for v in parsed) and len(set(parsed)) == len(parsed)
                        else:
                            keys = {p['key'] for p in spec['pairs']}
                            valid = isinstance(parsed, dict) and all(k in keys and isinstance(v, str) and v in options for k, v in parsed.items())
                        if not valid:
                            raise ValueError()
                    except (ValueError, TypeError) as exc:
                        raise WorkspaceError('invalid_answers', 400) from exc
            save_answers(sub, answers)
        elif action == 'work.submit':
            if data.get('confirmed') is not True or normalize_legacy_status(sub.status) not in {'IN_PROGRESS', 'RETURNED'}:
                raise WorkspaceError('conflict', 409)
            from app.task_workspace.service import _normalize_answer_spec
            if any(_normalize_answer_spec(at.task)['type'] not in _SIMPLE for at in sub.assignment.tasks if at.task):
                raise WorkspaceError('workspace_required', 409)
            from app.assignments.routes import submit_with_actor
            response, status = submit_with_actor(sid, user, {})
            payload = response.get_json() or {}
            if status != 200 or not payload.get('success'):
                raise WorkspaceError(payload.get('error') or 'conflict', status)
            return {'id': sid, 'status': payload.get('status')}
        else:
            raise WorkspaceError('unknown_action', 404)
        db.session.flush()
        # New answers are inserted by the shared draft service using foreign keys.
        # Reload the collection while the submission lock is held for a valid version.
        db.session.expire(sub, ['answers'])
        result = {'id': sid, 'status': sub.status, 'version': version(sub)}
        db.session.commit()
        return result
    except DraftError as exc:
        db.session.rollback()
        raise WorkspaceError(str(exc), exc.status) from exc


def review_action(user, role, data):
    if role not in {'teacher', 'tutor'}:
        raise WorkspaceError('work_forbidden')
    from app.auth.rbac_utils import has_permission
    if not has_permission(user, 'assignment.grade'):
        raise WorkspaceError('work_forbidden')
    sid = positive_id(data.get('id'))
    sub = Submission.query.filter_by(submission_id=sid).with_for_update().first() if sid else None
    if not sub or not authorized_assignment(user, sub.assignment_id, submission_id=sid, context=role):
        raise WorkspaceError('work_not_found', 404)
    _check_version(sub, data)
    if normalize_legacy_status(sub.status) not in {'SUBMITTED', 'IN_REVIEW', 'NEEDS_MANUAL_REVIEW', 'GRADED', 'RETURNED'}:
        raise WorkspaceError('conflict', 409)
    tasks = {t.assignment_task_id: t for t in sub.assignment.tasks}
    scores = data.get('scores') or []
    if not isinstance(scores, list) or len(scores) > len(tasks):
        raise WorkspaceError('invalid_scores', 400)
    seen = set()
    for row in scores:
        tid = positive_id(row.get('assignment_task_id')) if isinstance(row, dict) else None
        score = row.get('score') if isinstance(row, dict) else None
        if not tid or tid not in tasks or tid in seen or isinstance(score, bool) or not isinstance(score, int) or not 0 <= score <= tasks[tid].max_score:
            raise WorkspaceError('invalid_scores', 400)
        if len(str(row.get('comment') or '')) > 4000:
            raise WorkspaceError('invalid_scores', 400)
        seen.add(tid)
    mode = data.get('mode')
    if mode not in {'partial', 'publish', 'return'}:
        raise WorkspaceError('invalid_scores', 400)
    feedback = str(data.get('feedback') or '')
    if len(feedback) > 4000:
        raise WorkspaceError('invalid_scores', 400)
    return_ids = data.get('return_task_ids') or []
    if not isinstance(return_ids, list) or any(positive_id(i) not in tasks for i in return_ids):
        raise WorkspaceError('invalid_scores', 400)
    if mode == 'publish':
        already_scored = {a.assignment_task_id for a in sub.answers if a.score is not None}
        if set(tasks) - seen - already_scored:
            raise WorkspaceError('scores_required', 400)
    if mode == 'return' and not (return_ids or feedback.strip()):
        raise WorkspaceError('return_reason_required', 400)
    from app.assignments.routes import grade_with_actor
    payload = {'scores': scores, 'scores_only': mode == 'partial', 'status': 'RETURNED' if mode == 'return' else 'GRADED',
               'publish': mode == 'publish', 'teacher_feedback': feedback, 'return_assignment_task_ids': return_ids,
               'reviewed_assignment_task_ids': list(seen)}
    response, status = grade_with_actor(sid, user, payload, commit=False)
    result = response.get_json() or {}
    if status != 200 or not result.get('success'):
        raise WorkspaceError(result.get('error') or 'conflict', status)
    return {'id': sid, 'percentage': result.get('percentage'), 'published': bool(result.get('results_published_at'))}
