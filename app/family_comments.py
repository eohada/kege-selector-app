"""Explicitly published learning comments for confirmed family members."""
from __future__ import annotations

import re
import secrets

from flask import Blueprint, abort, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError

from core.db_models import FamilyTie, Student, User, db, utc_now


class FamilyLearningComment(db.Model):
    __tablename__ = 'family_learning_comments'

    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False, index=True)
    author_id = db.Column(db.Integer, db.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False)
    lesson_id = db.Column(db.Integer, db.ForeignKey('Lessons.lesson_id', ondelete='SET NULL'), nullable=True, index=True)
    request_key = db.Column(db.String(80), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utc_now)
    revoked_at = db.Column(db.DateTime(timezone=True))
    __table_args__ = (db.UniqueConstraint('author_id', 'request_key', name='uq_family_learning_comment_request'),)


class CommentError(ValueError):
    def __init__(self, code, status=403):
        super().__init__(code)
        self.code, self.status = code, status


def _teacher_students(user):
    from app.auth.rbac_utils import has_permission
    from app.telegram.application import available_contexts, _student_ids_for_context
    from app.telegram import sandbox_scope
    if user and sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user.id):
        return []
    if not user or not user.is_active or not {'teacher', 'tutor'}.intersection(available_contexts(user)) or not has_permission(user, 'assignment.grade'):
        return []
    return _student_ids_for_context(user, 'teacher')


def _student_id(value):
    from app.telegram.assignment_access import positive_id
    return positive_id(value)


def _record(row):
    from app.utils.timezone import format_utc_iso_z
    student = db.session.get(Student, row.student_id)
    author = db.session.get(User, row.author_id)
    author_name = ''
    if author:
        author_name = getattr(author, 'full_name', None) or author.username or ''
    return {'id': row.id, 'student_id': row.student_id, 'student_name': student.name if student else '',
            'lesson_id': getattr(row, 'lesson_id', None), 'author_name': author_name,
            'body': row.body, 'created_at': format_utc_iso_z(row.created_at), 'revoked': bool(row.revoked_at)}


def list_comments(user, role, student_id=None, *, search='', offset=0, limit=100):
    from app.auth.rbac_utils import has_permission
    from app.telegram.family_access import parent_students
    from app.telegram import sandbox_scope
    if not user or not user.is_active:
        raise CommentError('comment_forbidden')
    if sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user.id):
        raise CommentError('comment_forbidden')
    if role == 'parent' and user.is_parent() and has_permission(user, 'assignment.view'):
        ids = list(parent_students(user, 'learning'))
        query = FamilyLearningComment.query.filter(FamilyLearningComment.revoked_at.is_(None))
    elif role in {'teacher', 'tutor'}:
        ids = _teacher_students(user)
        query = FamilyLearningComment.query.filter_by(author_id=user.id)
    else:
        raise CommentError('comment_forbidden')
    if student_id is not None:
        sid = _student_id(student_id)
        if not sid or sid not in ids:
            raise CommentError('student_not_found', 404)
        ids = [sid]
    query = query.filter(FamilyLearningComment.student_id.in_(ids))
    if search:
        query = query.join(Student, Student.student_id == FamilyLearningComment.student_id).filter(
            or_(Student.name.ilike('%' + search + '%'), FamilyLearningComment.body.ilike('%' + search + '%')))
    return [_record(row) for row in query.order_by(FamilyLearningComment.created_at.desc(),
            FamilyLearningComment.id.desc()).offset(offset).limit(limit).all()]


def publish_comment(user, student_id, body, request_key, lesson_id=None):
    sid = _student_id(student_id)
    if not sid or sid not in _teacher_students(user):
        raise CommentError('student_not_found', 404)
    if not isinstance(body, str) or not 1 <= len(body.strip()) <= 2000:
        raise CommentError('invalid_comment', 400)
    if not isinstance(request_key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', request_key):
        raise CommentError('idempotency_key_required', 400)
    body = body.strip()
    lid = _student_id(lesson_id) if lesson_id is not None else None
    existing = FamilyLearningComment.query.filter_by(author_id=user.id, request_key=request_key).first()
    if existing:
        if existing.student_id != sid or existing.body != body:
            raise CommentError('idempotency_conflict', 409)
        return _record(existing)
    row = FamilyLearningComment(student_id=sid, author_id=user.id, lesson_id=lid, request_key=request_key, body=body)
    try:
        with db.session.begin_nested():
            db.session.add(row)
            db.session.flush()
    except IntegrityError:
        existing = FamilyLearningComment.query.filter_by(author_id=user.id, request_key=request_key).first()
        if not existing or existing.student_id != sid or existing.body != body:
            raise CommentError('idempotency_conflict', 409)
        return _record(existing)

    # Send a generic notice. The comment text is only read after a fresh family access check.
    student = db.session.get(Student, sid)
    if student and student.user_id:
        from app.notifications.service import notify_user
        from app.telegram import sandbox_scope
        parents = (User.query.join(FamilyTie, FamilyTie.parent_id == User.id)
                   .filter(FamilyTie.student_id == student.user_id, FamilyTie.is_confirmed.is_(True),
                           FamilyTie.access_level == 'full', User.is_active.is_(True), User.id != user.id))
        for parent in sandbox_scope.scoped(parents, User).all():
            notify_user(parent.id, kind='family_learning_comment', title='Новый комментарий преподавателя',
                        link_url='/family/learning-comments?student_id=' + str(sid),
                        meta={'recipient_role': 'parent', 'student_id': sid, 'comment_id': row.id,
                              'actor_user_id': user.id})
        try:
            from app.realtime.events import emit_submission_comment_event
            _author_name = getattr(user, 'username', '') or ''
            if getattr(user, 'profile', None):
                _author_name = f"{user.profile.first_name or ''} {user.profile.last_name or ''}".strip() or _author_name
            emit_submission_comment_event(
                comment_id=row.id,
                student=student,
                author_id=user.id,
                author_name=_author_name,
                author_role=str(getattr(user, 'role', '') or 'teacher'),
                text=body,
                is_family=True,
                teacher_only=False,
            )
        except Exception:
            pass
    return _record(row)


def revoke_comment(user, raw_id):
    cid = _student_id(raw_id)
    row = FamilyLearningComment.query.filter_by(id=cid).with_for_update().first() if cid else None
    if not row or row.author_id != getattr(user, 'id', None) or row.student_id not in _teacher_students(user):
        raise CommentError('comment_not_found', 404)
    if not row.revoked_at:
        row.revoked_at = utc_now()
    return _record(row)


def comment_recipient_allowed(user_id, meta):
    from app.telegram.family_access import parent_students
    from app.telegram import sandbox_scope
    if sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user_id):
        return False
    cid = _student_id(meta.get('comment_id'))
    sid = _student_id(meta.get('student_id'))
    user = db.session.get(User, user_id, populate_existing=True)
    row = db.session.get(FamilyLearningComment, cid, populate_existing=True) if cid else None
    return bool(user and row and not row.revoked_at and row.student_id == sid
                and sid in parent_students(user, 'learning'))


family_comments_bp = Blueprint('family_comments', __name__, url_prefix='/family')


@family_comments_bp.route('/learning-comments', methods=['GET', 'POST'])
@login_required
def learning_comments():
    from app.telegram.application import available_contexts
    contexts = available_contexts(current_user)
    role = request.values.get('role') or ('parent' if 'parent' in contexts else 'teacher')
    student_id = request.values.get('student_id')
    try:
        if request.method == 'POST':
            if request.form.get('confirmed') != 'yes':
                raise CommentError('confirmation_required', 400)
            if request.form.get('action') == 'publish' and role in {'teacher', 'tutor'}:
                publish_comment(
                    current_user,
                    student_id,
                    request.form.get('body'),
                    request.form.get('request_key'),
                    lesson_id=request.form.get('lesson_id'),
                )
            elif request.form.get('action') == 'revoke' and role in {'teacher', 'tutor'}:
                revoke_comment(current_user, request.form.get('id'))
            else:
                raise CommentError('comment_forbidden')
            db.session.commit()
            return redirect(url_for('family_comments.learning_comments', role=role, student_id=student_id))
        comments = list_comments(current_user, role, student_id)
    except CommentError as exc:
        db.session.rollback()
        abort(exc.status, description=exc.code)
    return render_template('family/learning_comments.html', comments=comments, role=role, student_id=student_id,
                           request_key=secrets.token_urlsafe(24))
