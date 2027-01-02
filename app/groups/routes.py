from __future__ import annotations

import logging

from flask import render_template, request, redirect, url_for, flash, abort
from flask_login import login_required, current_user
import csv
import io
from flask import Response

from sqlalchemy.orm import selectinload

from app.groups import groups_bp
from app.models import db, SchoolGroup, GroupStudent, Student, User, Lesson, LessonTask, Assignment, AssignmentTask, Submission
from app.auth.rbac_utils import has_permission, get_user_scope
from core.audit_logger import audit_logger

logger = logging.getLogger(__name__)


def _guard_groups_view():
    if not has_permission(current_user, 'groups.view'):
        abort(403)


def _guard_groups_manage():
    if not has_permission(current_user, 'groups.manage'):
        abort(403)


def _can_access_group(group: SchoolGroup) -> bool:
    """Ограничиваем доступ к группам: админ/создатель видит всё, остальные — только свои группы."""
    try:
        if current_user.is_admin() or current_user.is_creator():
            return True
    except Exception:
        pass
    return bool(group and getattr(group, 'owner_user_id', None) == getattr(current_user, 'id', None))


def _can_access_student_id(student_id: int) -> bool:
    scope = get_user_scope(current_user)
    if scope.get('can_see_all'):
        return True
    allowed = _resolve_accessible_student_ids(scope)
    return bool(allowed and student_id in allowed)


def _resolve_accessible_student_ids(scope: dict) -> list[int]:
    """
    scope.student_ids хранит User.id учеников.
    Здесь приводим к Student.student_id (потому что группы оперируют Students.student_id).
    """
    if not scope or scope.get('can_see_all'):
        return []
    user_ids = scope.get('student_ids') or []
    if not user_ids:
        return []

    from app.utils.qa_visibility import apply_active_student_user_filter
    student_ids: list[int] = []
    try:
        by_user_id = apply_active_student_user_filter(Student.query.filter(Student.user_id.in_(user_ids))).all()
        student_ids.extend([s.student_id for s in by_user_id if s])
    except Exception as e:
        logger.warning(f"Groups: failed map user_ids->student_ids: {e}")
    try:
        students_by_id = apply_active_student_user_filter(Student.query.filter(Student.student_id.in_(user_ids))).all()
        student_ids.extend([s.student_id for s in students_by_id if s])
    except Exception as e:
        logger.warning(f"Groups: failed map user_ids->student_ids via id fallback: {e}")

    seen = set()
    out: list[int] = []
    for sid in student_ids:
        if sid not in seen:
            seen.add(sid)
            out.append(sid)
    return out


def _filter_students_query(q):
    scope = get_user_scope(current_user)
    if scope.get('can_see_all'):
        return q
    allowed = _resolve_accessible_student_ids(scope)
    if not allowed:
        return q.filter(False)
    return q.filter(Student.student_id.in_(allowed))


@groups_bp.route('/groups')
@login_required
def groups_list():
    _guard_groups_view()
    q = SchoolGroup.query.options(
        selectinload(SchoolGroup.students).selectinload(GroupStudent.student).selectinload(Student.user)
    ).order_by(SchoolGroup.updated_at.desc(), SchoolGroup.created_at.desc())
    if not (current_user.is_admin() or current_user.is_creator()):
        q = q.filter(SchoolGroup.owner_user_id == current_user.id)

    q_text = (request.args.get('q') or '').strip()
    subject_filter = (request.args.get('subject') or '').strip()
    if q_text:
        try:
            q = q.filter(SchoolGroup.title.ilike(f'%{q_text}%'))
        except Exception:
            pass
    if subject_filter:
        try:
            q = q.filter(SchoolGroup.subject.ilike(f'%{subject_filter}%'))
        except Exception:
            pass

    groups = q.all()
    subject_options = sorted(
        {
            (g.subject or '').strip()
            for g in groups
            if (g.subject or '').strip()
        },
        key=lambda s: s.lower()
    )
    active_groups = [g for g in groups if (getattr(g, 'status', None) or '').lower() == 'active']
    total_members = sum(len(getattr(g, 'students', None) or []) for g in groups)
    return render_template(
        'groups_list.html',
        groups=groups,
        groups_filter_q=q_text,
        groups_filter_subject=subject_filter,
        groups_subject_options=subject_options,
        groups_active_count=len(active_groups),
        groups_total_members=total_members,
    )


@groups_bp.route('/groups/new', methods=['GET', 'POST'])
@login_required
def group_new():
    _guard_groups_manage()
    if request.method == 'POST':
        title = (request.form.get('title') or '').strip()
        if not title:
            flash('Название группы обязательно.', 'danger')
            return redirect(url_for('groups.group_new'))

        group = SchoolGroup(
            title=title,
            subject=(request.form.get('subject') or '').strip() or None,
            description=(request.form.get('description') or '').strip() or None,
            status=(request.form.get('status') or 'active').strip().lower() or 'active',
            owner_user_id=current_user.id,
        )
        if group.status not in ('active', 'archived'):
            group.status = 'active'
        db.session.add(group)
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            audit_logger.log_error(action='create_group', entity='SchoolGroup', error=str(e))
            flash('Не удалось создать группу.', 'danger')
            return redirect(url_for('groups.group_new'))

        try:
            audit_logger.log(
                action='create_group',
                entity='SchoolGroup',
                entity_id=group.group_id,
                status='success',
                metadata={
                    'title': group.title,
                    'subject': group.subject,
                    'status': group.status,
                },
            )
        except Exception:
            pass
        flash('Группа создана.', 'success')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    return render_template('group_form.html', is_new=True, group=None)


@groups_bp.route('/groups/<int:group_id>')
@login_required
def group_view(group_id: int):
    _guard_groups_view()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    from app.utils.qa_visibility import apply_active_student_user_filter
    members = apply_active_student_user_filter(
        GroupStudent.query.filter_by(group_id=group.group_id).join(Student, Student.student_id == GroupStudent.student_id)
    ).order_by(Student.name.asc()).all()

    can_manage = has_permission(current_user, 'groups.manage')

    available_students = []
    if can_manage:
        q = Student.query.filter_by(is_active=True).order_by(Student.name.asc())
        q = _filter_students_query(q)
        available_students = q.all()

    group_student_ids = [m.student_id for m in members if m and m.student_id]
    available_lessons = []
    if can_manage and group_student_ids:
        available_lessons = (
            Lesson.query
            .filter(Lesson.student_id.in_(group_student_ids))
            .order_by(Lesson.lesson_date.desc())
            .limit(100)
            .all()
        )

    return render_template(
        'group_view.html',
        group=group,
        members=members,
        can_manage=can_manage,
        available_students=available_students,
        available_lessons=available_lessons,
    )


@groups_bp.route('/groups/<int:group_id>/mass-assignment', methods=['POST'])
@login_required
def group_mass_assignment(group_id: int):
    _guard_groups_manage()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)

    from app.utils.qa_visibility import apply_active_student_user_filter
    members = apply_active_student_user_filter(
        GroupStudent.query.filter_by(group_id=group.group_id).join(Student, Student.student_id == GroupStudent.student_id)
    ).all()
    student_ids = [m.student_id for m in members if m and m.student_id]
    if not student_ids:
        flash('В группе нет учеников для массовой выдачи.', 'warning')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    lesson_id = request.form.get('lesson_id', type=int)
    title = (request.form.get('title') or '').strip()
    assignment_type = (request.form.get('assignment_type') or 'homework').strip().lower()
    deadline_raw = (request.form.get('deadline') or '').strip()

    if assignment_type not in ('homework', 'classwork', 'exam'):
        assignment_type = 'homework'
    if not lesson_id or not title or not deadline_raw:
        flash('Заполните все поля массовой выдачи: урок, название и дедлайн.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    lesson = Lesson.query.get(lesson_id)
    if not lesson:
        flash('Выбранный урок не найден.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    try:
        from datetime import datetime
        deadline = datetime.fromisoformat(deadline_raw)
    except Exception:
        flash('Некорректный формат дедлайна.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    lesson_task_rows = (
        LessonTask.query
        .filter_by(lesson_id=lesson.lesson_id, assignment_type=assignment_type)
        .all()
    )
    if not lesson_task_rows:
        flash('В выбранном уроке нет задач нужного типа для массовой выдачи.', 'warning')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    assignment = Assignment(
        title=title,
        description=f'Массовая выдача для группы «{group.title}»',
        assignment_type=assignment_type,
        deadline=deadline,
        created_by_id=current_user.id,
        lesson_id=lesson.lesson_id,
        is_active=True,
    )
    db.session.add(assignment)
    db.session.flush()

    for order_idx, lt in enumerate(lesson_task_rows):
        db.session.add(
            AssignmentTask(
                assignment_id=assignment.assignment_id,
                task_id=lt.task_id,
                order_index=order_idx,
            )
        )

    for sid in student_ids:
        db.session.add(
            Submission(
                assignment_id=assignment.assignment_id,
                student_id=sid,
                status='ASSIGNED',
            )
        )

    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='group_mass_assignment', entity='SchoolGroup', entity_id=group.group_id, error=str(e))
        flash('Не удалось выполнить массовую выдачу ДЗ.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    flash(f'Массовая выдача выполнена: {len(student_ids)} ученикам.', 'success')
    return redirect(url_for('assignments.assignment_view', assignment_id=assignment.assignment_id))


@groups_bp.route('/groups/<int:group_id>/edit', methods=['GET', 'POST'])
@login_required
def group_edit(group_id: int):
    _guard_groups_manage()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    if request.method == 'POST':
        title = (request.form.get('title') or '').strip()
        if not title:
            flash('Название группы обязательно.', 'danger')
            return redirect(url_for('groups.group_edit', group_id=group.group_id))

        group.title = title
        group.subject = (request.form.get('subject') or '').strip() or None
        group.description = (request.form.get('description') or '').strip() or None
        status = (request.form.get('status') or 'active').strip().lower()
        group.status = status if status in ('active', 'archived') else 'active'
        try:
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            audit_logger.log_error(action='update_group', entity='SchoolGroup', entity_id=group.group_id, error=str(e))
            flash('Не удалось обновить группу.', 'danger')
            return redirect(url_for('groups.group_edit', group_id=group.group_id))

        try:
            audit_logger.log(
                action='update_group',
                entity='SchoolGroup',
                entity_id=group.group_id,
                status='success',
                metadata={
                    'title': group.title,
                    'subject': group.subject,
                    'status': group.status,
                },
            )
        except Exception:
            pass
        flash('Группа обновлена.', 'success')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    return render_template('group_form.html', is_new=False, group=group)


@groups_bp.route('/groups/<int:group_id>/archive', methods=['POST'])
@login_required
def group_archive(group_id: int):
    _guard_groups_manage()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    group.status = 'archived' if (group.status or 'active') == 'active' else 'active'
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='archive_group', entity='SchoolGroup', entity_id=group.group_id, error=str(e))
        flash('Не удалось изменить статус группы.', 'danger')
        return redirect(url_for('groups.groups_list'))
    flash('Статус группы обновлён.', 'success')
    return redirect(url_for('groups.groups_list'))


@groups_bp.route('/groups/<int:group_id>/delete', methods=['POST'])
@login_required
def group_delete(group_id: int):
    _guard_groups_manage()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    GroupStudent.query.filter_by(group_id=group.group_id).delete()
    title = group.title
    db.session.delete(group)
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='delete_group', entity='SchoolGroup', entity_id=group.group_id, error=str(e))
        flash('Не удалось удалить группу.', 'danger')
        return redirect(url_for('groups.groups_list'))
    flash(f'Группа «{title}» удалена.', 'success')
    return redirect(url_for('groups.groups_list'))


@groups_bp.route('/groups/<int:group_id>/members/add', methods=['POST'])
@login_required
def group_member_add(group_id: int):
    _guard_groups_manage()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    student_id = request.form.get('student_id', type=int)
    if not student_id:
        flash('Выберите ученика.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    if not _can_access_student_id(student_id):
        abort(403)

    exists = GroupStudent.query.filter_by(group_id=group.group_id, student_id=student_id).first()
    if exists:
        flash('Ученик уже в группе.', 'warning')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    gs = GroupStudent(group_id=group.group_id, student_id=student_id, added_by_user_id=current_user.id)
    db.session.add(gs)
    try:
        from app.realtime.events import emit_student_event
        _st = Student.query.get(student_id)
        emit_student_event(
            'student.group_updated',
            _st,
            student_id=student_id,
            actor_id=getattr(current_user, 'id', None),
            extra_payload={'group_id': group.group_id, 'group_name': getattr(group, 'name', '') or '', 'action': 'added'},
        )
    except Exception:
        pass
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='group_member_add', entity='GroupStudent', error=str(e))
        flash('Не удалось добавить ученика в группу.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    try:
        audit_logger.log(
            action='group_member_add',
            entity='SchoolGroup',
            entity_id=group.group_id,
            status='success',
            metadata={
                'group_id': group.group_id,
                'student_id': student_id,
            },
        )
    except Exception:
        pass
    flash('Ученик добавлен в группу.', 'success')
    return redirect(url_for('groups.group_view', group_id=group.group_id))


@groups_bp.route('/groups/<int:group_id>/members/<int:member_id>/remove', methods=['POST'])
@login_required
def group_member_remove(group_id: int, member_id: int):
    _guard_groups_manage()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    member = GroupStudent.query.filter_by(id=member_id, group_id=group.group_id).first_or_404()

    if not _can_access_student_id(member.student_id):
        abort(403)

    db.session.delete(member)
    student_id = member.student_id
    try:
        from app.realtime.events import emit_student_event
        _st = Student.query.get(student_id)
        emit_student_event(
            'student.group_updated',
            _st,
            student_id=student_id,
            actor_id=getattr(current_user, 'id', None),
            extra_payload={'group_id': group.group_id, 'group_name': getattr(group, 'name', '') or '', 'action': 'removed'},
        )
    except Exception:
        pass
    try:
        db.session.commit()
    except Exception as e:
        db.session.rollback()
        audit_logger.log_error(action='group_member_remove', entity='GroupStudent', entity_id=member_id, error=str(e))
        flash('Не удалось удалить ученика из группы.', 'danger')
        return redirect(url_for('groups.group_view', group_id=group.group_id))

    try:
        audit_logger.log(
            action='group_member_remove',
            entity='SchoolGroup',
            entity_id=group.group_id,
            status='success',
            metadata={
                'group_id': group.group_id,
                'student_id': student_id,
                'member_id': member_id,
            },
        )
    except Exception:
        pass
    flash('Ученик удалён из группы.', 'success')
    return redirect(url_for('groups.group_view', group_id=group.group_id))


@groups_bp.route('/groups/<int:group_id>/export.csv')
@login_required
def group_export_csv(group_id: int):
    _guard_groups_view()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    from app.utils.qa_visibility import apply_active_student_user_filter
    members = apply_active_student_user_filter(
        GroupStudent.query.filter_by(group_id=group.group_id).join(Student, Student.student_id == GroupStudent.student_id)
    ).order_by(Student.name.asc()).all()

    try:
        audit_logger.log(
            action='export_group_csv',
            entity='SchoolGroup',
            entity_id=group.group_id,
            status='success',
            metadata={'members_count': len(members)},
        )
    except Exception:
        pass

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(['group_id', 'group_title', 'student_id', 'student_name', 'platform_id'])
    for m in members:
        s = m.student
        w.writerow([group.group_id, group.title, m.student_id, (s.name if s else ''), (s.platform_id if s else '')])

    csv_bytes = buf.getvalue().encode('utf-8-sig')
    filename = f'group-{group.group_id}.csv'
    return Response(
        csv_bytes,
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )


@groups_bp.route('/groups/<int:group_id>/export.pdf')
@login_required
def group_export_pdf(group_id: int):
    _guard_groups_view()
    group = SchoolGroup.query.get_or_404(group_id)
    if not _can_access_group(group):
        abort(403)
    from app.utils.qa_visibility import apply_active_student_user_filter
    members = apply_active_student_user_filter(
        GroupStudent.query.filter_by(group_id=group.group_id).join(Student, Student.student_id == GroupStudent.student_id)
    ).order_by(Student.name.asc()).all()

    html = render_template('group_roster_print.html', group=group, members=members)
    filename = f'group-{group.group_id}.pdf'

    try:
        from app.utils.pdf_export import html_to_pdf_bytes
        pdf_bytes = html_to_pdf_bytes(html)
    except Exception as e:
        logger.warning(f"PDF export not available, fallback to HTML: {e}")
        return Response(
            html,
            mimetype='text/html; charset=utf-8',
            headers={'Content-Disposition': f'inline; filename=\"{filename}.html\"'}
        )

    try:
        audit_logger.log(
            action='export_group_pdf',
            entity='SchoolGroup',
            entity_id=group.group_id,
            status='success',
            metadata={'members_count': len(members)},
        )
    except Exception:
        pass

    return Response(
        pdf_bytes,
        mimetype='application/pdf',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'}
    )

