"""Limit Telegram Sandbox administration to synthetic platform records."""
import os

from sqlalchemy import select

from app.models import Assignment, AuditLog, Lesson, LibraryMaterial, PlatformBugReport, Student, Tasks, User
from core.db_models import BugReport, Submission, TelegramDelivery
from app.telegram.sessions import ecosystem_enabled


def enabled():
    return os.environ.get('ENVIRONMENT', '').strip().lower() == 'sandbox' and ecosystem_enabled()


def users():
    return select(User.id).where(User.is_qa_pool.is_(True), User.username.startswith('oristera-telegram-qa-'))


def students():
    return select(Student.student_id).where(Student.user_id.in_(users()))


def scoped(query, model):
    if not enabled():
        return query
    if model is User:
        return query.filter(User.id.in_(users()))
    if model is Student:
        return query.filter(Student.user_id.in_(users()))
    if model is Lesson:
        return query.filter(Lesson.student_id.in_(students()), Lesson.teacher_id.in_(users()))
    if model is Assignment:
        return query.filter(Assignment.created_by_id.in_(users()))
    if model is Submission:
        assignments = select(Assignment.assignment_id).where(Assignment.created_by_id.in_(users()))
        return query.filter(Submission.student_id.in_(students()), Submission.assignment_id.in_(assignments))
    if model is BugReport:
        return query.filter(BugReport.reporter_id.in_(users()))
    if model is TelegramDelivery:
        return query.filter(TelegramDelivery.user_id.in_(users()))
    if model is LibraryMaterial:
        return query.filter(LibraryMaterial.teacher_id.in_(users()))
    if model is PlatformBugReport:
        return query.filter(PlatformBugReport.user_id.in_(users()))
    if model is Tasks:
        return query.filter(Tasks.created_by_id.in_(users()))
    if model is AuditLog:
        return query.filter(AuditLog.user_id.in_(users()))
    raise ValueError('Unsupported Sandbox scope')


def visible_record(session, model, identity):
    query = scoped(session.query(model), model)
    key = {User: User.id, PlatformBugReport: PlatformBugReport.id, Tasks: Tasks.task_id, AuditLog: AuditLog.id}[model]
    return query.filter(key == identity).first() if identity else None
