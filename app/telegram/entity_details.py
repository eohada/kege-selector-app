"""Role-scoped detail views; internal teacher notes never enter family views."""
from __future__ import annotations

from sqlalchemy import func, or_

from app.auth.rbac_utils import has_permission
from app.models import Assignment, AuditLog, Lesson, LessonOutcome, Student, Submission, User, UserAchievement, db
from app.telegram.assignment_access import positive_id
from app.telegram.family_access import parent_students
from app.telegram import sandbox_scope
from app.telegram.workspace import WorkspaceError, _scope
from app.utils.timezone import format_utc_iso_z


def _missing():
    raise WorkspaceError('entity_not_found', 404)


def _student(user, role, raw, area):
    sid = positive_id(raw)
    if not sid or sid not in _scope(user, role, area):
        _missing()
    student = db.session.get(Student, sid)
    if not student or not student.is_active:
        _missing()
    return student


def student_detail(user, role, raw, area='learning'):
    student = _student(user, role, raw, area)
    sid = student.student_id
    result = {'name': student.name, 'balance': student.lessons_balance}
    if area == 'finance':
        from app.telegram.finance import finance_summary
        result['finance'] = finance_summary(user, role, student)
        if student.user_id and role in {'student', 'parent'}:
            from app.utils.subscription_access import get_course_lesson_balance_summary
            result['courses'] = [{k: (v.isoformat() if k == 'ends_at' and v else v)
                                  for k, v in course.items() if k in ('label', 'lessons_remaining', 'is_unlimited', 'ends_at')}
                                 for course in get_course_lesson_balance_summary(student.user_id)['courses']]
        return result
    lessons = sandbox_scope.scoped(Lesson.query, Lesson).filter_by(student_id=sid)
    if role in {'teacher', 'tutor'}:
        from app.schedule.ownership_service import get_active_tutor_ids_for_student
        legacy = Lesson.teacher_id.is_(None) if get_active_tutor_ids_for_student(student) == {user.id} else False
        lessons = lessons.filter(or_(Lesson.teacher_id == user.id, legacy))
    result['lessons'] = {status: lessons.filter(Lesson.status == status).count()
                         for status in ('completed', 'planned', 'cancelled')}
    if has_permission(user, 'gradebook.view'):
        query = db.session.query(func.avg(Submission.percentage), func.count(Submission.submission_id)).join(
            Assignment, Assignment.assignment_id == Submission.assignment_id).filter(
            Submission.student_id == sid, Submission.results_published_at.isnot(None))
        query = sandbox_scope.scoped(query, Assignment)
        if role in {'teacher', 'tutor'}:
            query = query.filter(or_(Assignment.created_by_id == user.id,
                db.session.query(Lesson.lesson_id).filter(Lesson.lesson_id == Assignment.lesson_id,
                                                         Lesson.teacher_id == user.id).exists()))
        values = query.first()
        result['published_average'] = round(float(values[0]), 1) if values[0] is not None else None
        result['published_count'] = values[1]
        if role in {'teacher', 'tutor'}:
            from app.telegram.learning_insights import progress_summary
            result['progress'] = progress_summary([sid], teacher_id=user.id)
    if role in {'student', 'teacher', 'tutor'}:
        result['xp'], result['level'] = student.xp, student.level
        result['achievements'] = [r.achievement_key for r in UserAchievement.query.filter_by(student_id=sid)
                                  .order_by(UserAchievement.unlocked_at.desc()).limit(20).all()]
    if role in {'teacher', 'tutor'} and student.mentor_id == user.id:
        from app.telegram.student_notes import read_notes
        notes = read_notes(user, role, sid)
        result['private_notes'] = notes['text']
        result['notes_version'] = notes['version']
        result['can_edit_notes'] = notes['can_edit']
        if not notes['can_edit']:
            from app.telegram.deep_links import student as student_link
            result['notes_profile_url'] = student_link(sid)
        result['strengths'] = (student.strengths or '')[:2000]
        result['weaknesses'] = (student.weaknesses or '')[:2000]
    return result


def authorized_lesson(user, role, raw):
    if role not in {'student', 'parent', 'teacher', 'tutor'} or not has_permission(user, 'schedule.view'):
        _missing()
    lid = positive_id(raw)
    lesson = sandbox_scope.scoped(Lesson.query, Lesson).filter_by(lesson_id=lid).first() if lid else None
    if not lesson or not lesson.student_id:
        _missing()
    _student(user, role, lesson.student_id, 'schedule')
    if role in {'teacher', 'tutor'}:
        from app.schedule.ownership_service import get_active_tutor_ids_for_student
        student = db.session.get(Student, lesson.student_id)
        if lesson.teacher_id != user.id and not (lesson.teacher_id is None and get_active_tutor_ids_for_student(student) == {user.id}):
            _missing()
    return lesson


def lesson_detail(user, role, raw):
    lesson = authorized_lesson(user, role, raw)
    lid = lesson.lesson_id
    result = {'topic': lesson.topic, 'subject': lesson.subject, 'status': lesson.status,
              'starts_at': format_utc_iso_z(lesson.lesson_date), 'duration': lesson.duration}
    result['can_edit'] = False
    if role in {'teacher', 'tutor'} and lesson.status in {'planned', 'in_progress'}:
        from app.schedule.telegram_commands import can_edit
        result['can_edit'] = can_edit(user, lesson)
    if role in {'student', 'teacher', 'tutor'}:
        from app.telegram import deep_links
        from app.telegram.lesson_materials import public_files
        result['materials'] = public_files(lesson)
        result['url'] = deep_links.lesson(lid) if lesson.status != 'cancelled' else None
    if role == 'parent' and lesson.student_id not in parent_students(user, 'learning'):
        return result
    outcome = LessonOutcome.query.filter_by(lesson_id=lid).first()
    if outcome and lesson.status == 'completed':
        result['mastery'] = outcome.mastery
        result['covered'] = [v[:200] for v in (outcome.covered or []) if isinstance(v, str)][:20] if isinstance(outcome.covered, list) else []
        if role in {'teacher', 'tutor'}:
            result['private_notes'] = (outcome.teacher_note or '')[:4000]
    return result


def admin_user_detail(user, raw):
    if not has_permission(user, 'user.view_list'):
        _missing()
    uid = positive_id(raw)
    row = sandbox_scope.visible_record(db.session, User, uid)
    if not row:
        _missing()
    return {'name': row.username, 'roles': sorted(row.roles()), 'active': row.is_active}


def activity_detail(user, raw):
    if not has_permission(user, 'audit.view'):
        _missing()
    aid = positive_id(raw)
    row = sandbox_scope.visible_record(db.session, AuditLog, aid)
    if not row or row.action not in {'support_ticket_updated', 'task_formator_status', 'support_ticket_comment_added'}:
        _missing()
    meta = row.get_metadata() or {}
    return {'action': row.action, 'entity': row.entity, 'entity_id': row.entity_id,
            'reason': str(meta.get('reason') or '')[:300]}
