"""
Atomic student transfer service between teachers (MT-025, MT-026).

Transfers one or more students from `from_teacher_id` to `to_teacher_id`
within a single DB transaction, synchronizing:
  1. Enrollment (and TeacherStudent + Student.mentor_id)
  2. Future planned/scheduled Lessons (and RecurringLessonSlot) — never touching completed/past history
  3. Pending/ungraded Assignments & Submissions
  4. Open LessonRescheduleRequest & CallRequest counts + AuditLog + notification
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from app.models import (
    Assignment,
    AssignmentTask,
    AuditLog,
    CallRequest,
    Enrollment,
    Lesson,
    LessonRescheduleRequest,
    RecurringLessonSlot,
    Student,
    Submission,
    TeacherStudent,
    User,
    UserNotification,
    db,
    moscow_now,
    utc_now,
)

logger = logging.getLogger(__name__)

PENDING_SUBMISSION_STATUSES = (
    'ASSIGNED',
    'IN_PROGRESS',
    'SUBMITTED',
    'NEEDS_MANUAL_REVIEW',
    'RETURNED',
)

OPEN_CALL_REQUEST_STATUSES = ('new', 'in_progress', 'seen')


def _normalize_dt_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_students(student_ids: list[int]) -> list[Student]:
    """Resolve student_ids accepting either Student.student_id or Student.user_id."""
    clean_ids = sorted({int(x) for x in (student_ids or []) if str(x).strip().isdigit()})
    if not clean_ids:
        return []
    by_pk = Student.query.filter(Student.student_id.in_(clean_ids)).all()
    found_pks = {s.student_id for s in by_pk}
    found_uids = {s.user_id for s in by_pk if s.user_id}
    missing = [cid for cid in clean_ids if cid not in found_pks and cid not in found_uids]
    if missing:
        by_uid = Student.query.filter(Student.user_id.in_(missing)).all()
        by_pk.extend(by_uid)
    seen = set()
    result = []
    for st in by_pk:
        if st.student_id not in seen:
            seen.add(st.student_id)
            result.append(st)
    return result


def preview_student_transfer(
    *,
    student_ids: list[int],
    from_teacher_id: int,
    to_teacher_id: int,
    move_future_lessons: bool = True,
    reassign_pending_assignments: bool = True,
    subject_filter: str | None = None,
) -> dict:
    """Read-only preview of all entities that will be affected by a transfer."""
    from_teacher = User.query.get(int(from_teacher_id))
    to_teacher = User.query.get(int(to_teacher_id))
    if not from_teacher or not to_teacher:
        raise ValueError('Указанный преподаватель не найден.')
    if int(from_teacher_id) == int(to_teacher_id):
        raise ValueError('Исходный и целевой преподаватель должны различаться.')

    students = _resolve_students(student_ids)
    if not students:
        raise ValueError('Не выбрано ни одного ученика для перевода.')

    now_utc = utc_now()
    student_pk_ids = [s.student_id for s in students]
    student_user_ids = [s.user_id for s in students if s.user_id]

    enr_q = Enrollment.query.filter(
        Enrollment.tutor_id == int(from_teacher_id),
        Enrollment.student_id.in_(student_user_ids) if student_user_ids else False,
        Enrollment.status == 'active',
    )
    if subject_filter:
        enr_q = enr_q.filter(Enrollment.subject == subject_filter)
    active_enrollments = enr_q.all() if student_user_ids else []

    future_lessons = []
    if move_future_lessons:
        cand_lessons = Lesson.query.filter(
            Lesson.student_id.in_(student_pk_ids),
            Lesson.teacher_id == int(from_teacher_id),
            Lesson.status.in_(('planned', 'scheduled')),
        ).all()
        for l in cand_lessons:
            ldt = _normalize_dt_utc(l.lesson_date)
            if ldt is not None and ldt >= now_utc:
                future_lessons.append(l)

    recurring_slots = []
    if move_future_lessons:
        recurring_slots = RecurringLessonSlot.query.filter(
            RecurringLessonSlot.student_id.in_(student_pk_ids),
            RecurringLessonSlot.owner_user_id == int(from_teacher_id),
            RecurringLessonSlot.is_active.is_(True),
        ).all()

    pending_submissions = []
    if reassign_pending_assignments:
        pending_submissions = (
            Submission.query.join(Assignment, Assignment.assignment_id == Submission.assignment_id)
            .filter(
                Submission.student_id.in_(student_pk_ids),
                Assignment.created_by_id == int(from_teacher_id),
                Submission.status.in_(PENDING_SUBMISSION_STATUSES),
            )
            .all()
        )

    future_lesson_ids = [l.lesson_id for l in future_lessons]
    open_reschedules = (
        LessonRescheduleRequest.query.filter(
            LessonRescheduleRequest.lesson_id.in_(future_lesson_ids),
            LessonRescheduleRequest.status == 'pending',
        ).count()
        if future_lesson_ids
        else 0
    )

    open_call_requests = CallRequest.query.filter(
        CallRequest.student_id.in_(student_pk_ids),
        CallRequest.status.in_(OPEN_CALL_REQUEST_STATUSES),
    ).count()

    completed_lessons_preserved = Lesson.query.filter(
        Lesson.student_id.in_(student_pk_ids),
        Lesson.teacher_id == int(from_teacher_id),
        Lesson.status == 'completed',
    ).count()

    return {
        'from_teacher': {
            'id': from_teacher.id,
            'name': (getattr(from_teacher, 'full_name', None) or from_teacher.username),
        },
        'to_teacher': {
            'id': to_teacher.id,
            'name': (getattr(to_teacher, 'full_name', None) or to_teacher.username),
        },
        'students': [
            {
                'student_id': s.student_id,
                'user_id': s.user_id,
                'name': s.name,
                'lessons_balance': int(s.lessons_balance or 0),
            }
            for s in students
        ],
        'counts': {
            'students': len(students),
            'enrollments': len(active_enrollments),
            'future_lessons': len(future_lessons),
            'recurring_slots': len(recurring_slots),
            'pending_submissions': len(pending_submissions),
            'open_reschedules': int(open_reschedules),
            'open_call_requests': int(open_call_requests),
            'completed_lessons_preserved': int(completed_lessons_preserved),
        },
        'options': {
            'move_future_lessons': bool(move_future_lessons),
            'reassign_pending_assignments': bool(reassign_pending_assignments),
            'subject_filter': subject_filter or None,
        },
    }


def execute_student_transfer(
    *,
    student_ids: list[int],
    from_teacher_id: int,
    to_teacher_id: int,
    actor_user_id: int,
    move_future_lessons: bool = True,
    reassign_pending_assignments: bool = True,
    subject_filter: str | None = None,
    notify_new_teacher: bool = True,
    reason: str | None = None,
) -> dict:
    """Atomically transfer students from `from_teacher_id` to `to_teacher_id`."""
    from_teacher_id = int(from_teacher_id)
    to_teacher_id = int(to_teacher_id)
    actor_user_id = int(actor_user_id)

    from_teacher = User.query.get(from_teacher_id)
    to_teacher = User.query.get(to_teacher_id)
    if not from_teacher or not to_teacher:
        raise ValueError('Указанный преподаватель не найден.')
    if from_teacher_id == to_teacher_id:
        raise ValueError('Исходный и целевой преподаватель должны различаться.')

    students = _resolve_students(student_ids)
    if not students:
        raise ValueError('Не выбрано ни одного ученика для перевода.')

    now_utc = utc_now()
    now_msk = moscow_now()
    student_pk_ids = [s.student_id for s in students]
    student_pk_set = set(student_pk_ids)
    student_user_ids = [s.user_id for s in students if s.user_id]

    transferred_enrollments = 0
    updated_teacher_students = 0
    updated_mentors = 0
    moved_lessons = 0
    moved_slots = 0
    reassigned_submissions = 0
    open_reschedules = 0
    open_call_requests = 0

    try:
        # 1. Synchronize Enrollment, TeacherStudent, Student.mentor_id
        for st in students:
            if st.user_id:
                enr_q = Enrollment.query.filter(
                    Enrollment.tutor_id == from_teacher_id,
                    Enrollment.student_id == st.user_id,
                    Enrollment.status == 'active',
                )
                if subject_filter:
                    enr_q = enr_q.filter(Enrollment.subject == subject_filter)
                old_enrs = enr_q.all()

                if old_enrs:
                    for enr in old_enrs:
                        enr.status = 'transferred'
                        enr.updated_at = now_msk
                        existing_new = Enrollment.query.filter_by(
                            student_id=st.user_id,
                            tutor_id=to_teacher_id,
                            subject=enr.subject,
                        ).first()
                        if existing_new:
                            existing_new.status = 'active'
                            existing_new.updated_at = now_msk
                        else:
                            db.session.add(
                                Enrollment(
                                    student_id=st.user_id,
                                    tutor_id=to_teacher_id,
                                    subject=enr.subject or 'Общий курс',
                                    status='active',
                                    settings=enr.settings,
                                    created_at=now_msk,
                                    updated_at=now_msk,
                                )
                            )
                        transferred_enrollments += 1
                else:
                    # Student may have been linked via TeacherStudent/mentor_id without an Enrollment row
                    default_subj = subject_filter or (st.category or 'Общий курс')
                    existing_new = Enrollment.query.filter_by(
                        student_id=st.user_id,
                        tutor_id=to_teacher_id,
                        subject=default_subj,
                    ).first()
                    if existing_new:
                        existing_new.status = 'active'
                        existing_new.updated_at = now_msk
                    else:
                        db.session.add(
                            Enrollment(
                                student_id=st.user_id,
                                tutor_id=to_teacher_id,
                                subject=default_subj,
                                status='active',
                                created_at=now_msk,
                                updated_at=now_msk,
                            )
                        )
                    transferred_enrollments += 1

                # Check if old teacher still has ANY other active enrollment with this student (e.g., another subject)
                remaining_old_enrs = Enrollment.query.filter(
                    Enrollment.tutor_id == from_teacher_id,
                    Enrollment.student_id == st.user_id,
                    Enrollment.status == 'active',
                ).count()

                if remaining_old_enrs == 0:
                    old_ts = TeacherStudent.query.filter_by(
                        teacher_id=from_teacher_id,
                        student_id=st.user_id,
                    ).first()
                    if old_ts:
                        old_ts.status = 'archived'
                        old_ts.updated_at = now_msk
                        updated_teacher_students += 1

                    new_ts = TeacherStudent.query.filter_by(
                        teacher_id=to_teacher_id,
                        student_id=st.user_id,
                    ).first()
                    if new_ts:
                        new_ts.status = 'active'
                        new_ts.updated_at = now_msk
                    else:
                        db.session.add(
                            TeacherStudent(
                                teacher_id=to_teacher_id,
                                student_id=st.user_id,
                                status='active',
                                created_at=now_msk,
                                updated_at=now_msk,
                            )
                        )
                        updated_teacher_students += 1

            # Sync legacy Student.mentor_id if it pointed to from_teacher_id
            if getattr(st, 'mentor_id', None) == from_teacher_id:
                st.mentor_id = to_teacher_id
                updated_mentors += 1

        # 2. Move ONLY future planned/scheduled Lessons & active RecurringLessonSlots
        moved_lesson_ids = []
        if move_future_lessons:
            cand_lessons = Lesson.query.filter(
                Lesson.student_id.in_(student_pk_ids),
                Lesson.teacher_id == from_teacher_id,
                Lesson.status.in_(('planned', 'scheduled')),
            ).all()
            for l in cand_lessons:
                ldt = _normalize_dt_utc(l.lesson_date)
                if ldt is not None and ldt >= now_utc:
                    l.teacher_id = to_teacher_id
                    l.updated_at = now_utc
                    moved_lessons += 1
                    moved_lesson_ids.append(l.lesson_id)

            slots = RecurringLessonSlot.query.filter(
                RecurringLessonSlot.student_id.in_(student_pk_ids),
                RecurringLessonSlot.owner_user_id == from_teacher_id,
                RecurringLessonSlot.is_active.is_(True),
            ).all()
            for sl in slots:
                sl.owner_user_id = to_teacher_id
                moved_slots += 1

        # 3. Reassign pending/ungraded Assignments & Submissions without harming other students
        if reassign_pending_assignments:
            pending_subs = (
                Submission.query.join(Assignment, Assignment.assignment_id == Submission.assignment_id)
                .filter(
                    Submission.student_id.in_(student_pk_ids),
                    Assignment.created_by_id == from_teacher_id,
                    Submission.status.in_(PENDING_SUBMISSION_STATUSES),
                )
                .all()
            )
            subs_by_asgn: dict[int, list[Submission]] = {}
            for sub in pending_subs:
                subs_by_asgn.setdefault(sub.assignment_id, []).append(sub)

            for asgn_id, subs in subs_by_asgn.items():
                asgn = Assignment.query.get(asgn_id)
                if not asgn:
                    continue
                other_subs_count = Submission.query.filter(
                    Submission.assignment_id == asgn_id,
                    Submission.student_id.notin_(student_pk_set),
                ).count()
                if other_subs_count == 0:
                    asgn.created_by_id = to_teacher_id
                    reassigned_submissions += len(subs)
                else:
                    # Clone assignment for to_teacher_id so other students of from_teacher_id stay untouched
                    cloned = Assignment(
                        title=asgn.title,
                        description=asgn.description,
                        assignment_type=asgn.assignment_type,
                        deadline=asgn.deadline,
                        hard_deadline=asgn.hard_deadline,
                        hide_before_start=asgn.hide_before_start,
                        allow_separate_submission=asgn.allow_separate_submission,
                        time_limit_minutes=asgn.time_limit_minutes,
                        created_by_id=to_teacher_id,
                        lesson_id=asgn.lesson_id,
                        is_active=asgn.is_active,
                    )
                    db.session.add(cloned)
                    db.session.flush()
                    orig_tasks = AssignmentTask.query.filter_by(assignment_id=asgn_id).all()
                    for ot in orig_tasks:
                        db.session.add(
                            AssignmentTask(
                                assignment_id=cloned.assignment_id,
                                task_id=ot.task_id,
                                order_index=ot.order_index,
                                max_score=ot.max_score,
                                max_attempts=ot.max_attempts,
                            )
                        )
                    for sub in subs:
                        sub.assignment_id = cloned.assignment_id
                        reassigned_submissions += 1

        # 4. Count linked open reschedule/call requests
        if moved_lesson_ids:
            open_reschedules = LessonRescheduleRequest.query.filter(
                LessonRescheduleRequest.lesson_id.in_(moved_lesson_ids),
                LessonRescheduleRequest.status == 'pending',
            ).count()

        open_call_requests = CallRequest.query.filter(
            CallRequest.student_id.in_(student_pk_ids),
            CallRequest.status.in_(OPEN_CALL_REQUEST_STATUSES),
        ).count()

        summary = {
            'from_teacher_id': from_teacher_id,
            'to_teacher_id': to_teacher_id,
            'student_ids': student_pk_ids,
            'transferred_enrollments': transferred_enrollments,
            'updated_teacher_students': updated_teacher_students,
            'updated_mentors': updated_mentors,
            'moved_future_lessons': moved_lessons,
            'moved_recurring_slots': moved_slots,
            'reassigned_submissions': reassigned_submissions,
            'open_reschedules': int(open_reschedules),
            'open_call_requests': int(open_call_requests),
            'reason': (reason or '').strip()[:300] or None,
        }

        # 5. AuditLog entry
        db.session.add(
            AuditLog(
                user_id=actor_user_id,
                action='teacher_student_transfer',
                entity='Student',
                entity_id=student_pk_ids[0] if len(student_pk_ids) == 1 else None,
                status='success',
                meta_data=json.dumps(summary, ensure_ascii=False),
            )
        )

        # 6. Notify receiving teacher
        if notify_new_teacher:
            names_preview = ', '.join(s.name for s in students[:3])
            if len(students) > 3:
                names_preview += f' и ещё {len(students) - 3}'
            db.session.add(
                UserNotification(
                    user_id=to_teacher_id,
                    kind='student_transfer',
                    title=f'Вам переведены ученики ({len(students)})',
                    body=f'Ученики: {names_preview}. Перенесено будущих уроков: {moved_lessons}, активных работ: {reassigned_submissions}.',
                    link_url='/students',
                )
            )

        db.session.commit()
        return {'success': True, 'summary': summary}
    except Exception:
        db.session.rollback()
        logger.exception('Atomic student transfer failed')
        raise
