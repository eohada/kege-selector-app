"""Analytics Center 360° aggregation service (v3.50.1).

Upgrades over v3.50.0:
- Honest single-source-of-truth formulas: KPI cards, 4 work-type tiles, and students table agree 1-to-1
- Accurate classwork calculation from LessonTasks (handles answered pending rows, no '0/0 (из N)')
- Real LessonOutcomes (covered, mastery, next_action, teacher_note, comprehension_score, etc.),
  Lessons.notes, Lessons.homework_result_notes, Lessons.review_summaries
- 360° Dossier includes TeacherStudentNote + historical Student.notes + lesson notes feed + student card
- Transparent formula tooltips ('?') and breakdown text for every KPI & work-type tile
- Parent report strictly excludes ALL private notes (TeacherStudentNote, Student.notes, Lesson.notes, LessonOutcome.teacher_note)
"""
from __future__ import annotations

import csv
import io
import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, exists, func, or_
from sqlalchemy.orm import aliased, joinedload

from app.models import (
    AnalyticsEvent,
    Answer,
    Assignment,
    AssignmentTask,
    Course,
    DiagnosticCheckpointLink,
    GradebookEntry,
    GroupStudent,
    Lesson,
    LessonOutcome,
    LessonRescheduleEvent,
    LessonTask,
    RematchQueue,
    SchoolGroup,
    Student,
    StudentDiagnosticCheckpoint,
    Submission,
    Tasks,
    TeacherStudentNote,
    User,
    UserProfile,
    db,
    utc_now,
)
from app.utils.datetime_utc import effective_timezone_name
from app.utils.qa_visibility import (
    apply_active_lesson_user_filter,
    apply_active_student_user_filter,
    apply_group_qa_filter,
    apply_lesson_qa_filter,
    apply_student_qa_filter,
)
from app.utils.relationship_scope import get_student_pk_ids_for_tutor, is_creator_or_admin
from app.utils.user_lifecycle import collect_existing_avatar_files, make_initials, resolve_safe_avatar_url

logger = logging.getLogger(__name__)

WORK_TYPES = ('classwork', 'homework', 'test', 'exam')
WORK_TYPE_LABELS = {
    'classwork': 'Классная',
    'homework': 'ДЗ',
    'test': 'Контрольная',
    'exam': 'Пробник',
}
WORK_TYPE_LABELS_LONG = {
    'classwork': 'Классная работа',
    'homework': 'Домашняя работа',
    'test': 'Контрольная работа',
    'exam': 'Пробник',
}
MASTERY_LABELS = {
    'high': 'Высокое',
    'good': 'Хорошее',
    'medium': 'Среднее',
    'partial': 'Частичное',
    'low': 'Низкое',
    'needs_work': 'Нужна доработка',
}
VALID_PERIODS = ('7d', '30d', 'month', 'year', 'all', 'custom')
VALID_MODES = ('all', 'group', 'custom')


def _to_utc_aware(dt: Any) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, date) and not isinstance(dt, datetime):
        return datetime.combine(dt, time.min, tzinfo=timezone.utc)
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_local_dt(dt: Any, tz_name: str, fmt: str = '%d.%m.%Y %H:%M') -> str:
    aware = _to_utc_aware(dt)
    if not aware:
        return '—'
    try:
        return aware.astimezone(ZoneInfo(tz_name)).strftime(fmt)
    except Exception:
        return aware.strftime(fmt)


def _format_local_date(dt: Any, tz_name: str) -> str:
    return _format_local_dt(dt, tz_name, '%d.%m.%Y')


def _resolve_period_bounds(
    period: str,
    date_from_raw: str | None,
    date_to_raw: str | None,
    tz_name: str,
) -> tuple[str, datetime | None, datetime | None, str | None, str | None]:
    p = (period or '30d').strip().lower()
    if p not in VALID_PERIODS:
        p = '30d'
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    today_local = utc_now().astimezone(tz).date()
    if p == 'all':
        return 'all', None, None, None, None

    if p == '7d':
        start_d, end_d = today_local - timedelta(days=6), today_local
    elif p == '30d':
        start_d, end_d = today_local - timedelta(days=29), today_local
    elif p == 'month':
        start_d, end_d = today_local.replace(day=1), today_local
    elif p == 'year':
        sy = today_local.year if today_local.month >= 9 else today_local.year - 1
        start_d, end_d = date(sy, 9, 1), today_local
    else:
        start_d = end_d = None
        if date_from_raw:
            try:
                start_d = date.fromisoformat(date_from_raw.strip()[:10])
            except ValueError:
                start_d = None
        if date_to_raw:
            try:
                end_d = date.fromisoformat(date_to_raw.strip()[:10])
            except ValueError:
                end_d = None
        if start_d and end_d and start_d > end_d:
            start_d, end_d = end_d, start_d

    start_utc = datetime.combine(start_d, time.min, tzinfo=tz).astimezone(timezone.utc) if start_d else None
    end_utc = datetime.combine(end_d, time(23, 59, 59, 999999), tzinfo=tz).astimezone(timezone.utc) if end_d else None
    return (
        p,
        start_utc,
        end_utc,
        start_d.isoformat() if start_d else None,
        end_d.isoformat() if end_d else None,
    )


def _in_range(dt: Any, start_utc: datetime | None, end_utc: datetime | None) -> bool:
    if start_utc is None and end_utc is None:
        return True
    aware = _to_utc_aware(dt)
    if aware is None:
        return False
    if start_utc is not None and aware < start_utc:
        return False
    if end_utc is not None and aware > end_utc:
        return False
    return True


def _normalize_work_type(raw: str | None) -> str | None:
    v = (raw or '').strip().lower()
    if v in WORK_TYPES:
        return v
    if v == 'control_work':
        return 'test'
    if v == 'mock_exam':
        return 'exam'
    return None


def _lesson_task_state(lt: LessonTask) -> tuple[bool, bool, bool]:
    """Return (is_done, is_checked, is_correct) honestly from real LessonTasks columns."""
    st = (lt.status or '').strip().lower()
    has_answer = bool((lt.student_answer or '').strip() or (lt.student_submission or '').strip())
    is_checked = (lt.submission_correct is not None) or (st == 'graded')
    is_done = is_checked or has_answer or (st == 'submitted')
    is_correct = bool(lt.submission_correct is True)
    return is_done, is_checked, is_correct


def _format_classwork_label(total: int, done: int, checked: int, correct: int) -> str:
    if total <= 0:
        return '—'
    if checked > 0:
        pct = round((correct / checked) * 100)
        return f'верно {correct}/{checked} ({pct}%) · выдано {total}'
    if done > 0:
        return f'сдано {done}/{total} · ждёт проверки'
    return f'выдано {total} · не начато'


def _covered_to_text(covered: Any) -> list[str]:
    if not covered:
        return []
    if isinstance(covered, str):
        return [covered.strip()] if covered.strip() else []
    if isinstance(covered, list):
        out = []
        for item in covered:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                t = item.get('title') or item.get('topic') or item.get('name') or ''
                if str(t).strip():
                    out.append(str(t).strip())
        return out
    return []


def _review_summary_text(summaries: Any) -> str:
    if not summaries or not isinstance(summaries, dict):
        return ''
    parts = []
    for k, v in summaries.items():
        if not v:
            continue
        label = WORK_TYPE_LABELS.get(k, k)
        if isinstance(v, dict):
            comment = (v.get('comment') or v.get('summary') or v.get('notes') or '').strip()
            status = (v.get('status') or '').strip()
            pct = v.get('percent') if v.get('percent') is not None else v.get('score_percent')
            seg = label
            if pct is not None:
                seg += f': {pct}%'
            elif status:
                seg += f': {status}'
            if comment:
                seg += f' — {comment[:140]}'
            parts.append(seg)
        elif isinstance(v, str) and v.strip():
            parts.append(f'{label}: {v.strip()[:140]}')
    return ' · '.join(parts)


def _get_family_comments_for_students(student_ids: list[int], tz_name: str) -> list[dict[str, Any]]:
    if not student_ids:
        return []
    try:
        from app.family_comments import FamilyLearningComment
        rows = (
            FamilyLearningComment.query
            .filter(
                FamilyLearningComment.student_id.in_(student_ids),
                FamilyLearningComment.revoked_at.is_(None),
            )
            .order_by(FamilyLearningComment.created_at.desc())
            .limit(120)
            .all()
        )
        author_ids = list({int(r.author_id) for r in rows if r.author_id})
        authors = {
            int(u.id): u for u in User.query.filter(User.id.in_(author_ids)).all()
        } if author_ids else {}
        out = []
        for r in rows:
            author = authors.get(int(r.author_id)) if r.author_id else None
            author_name = (
                getattr(author, 'full_name', None) or getattr(author, 'username', None) or 'Пользователь'
            ) if author else 'Пользователь'
            out.append({
                'id': r.id,
                'student_id': r.student_id,
                'body': r.body or '',
                'author_name': author_name,
                'author_role': getattr(author, 'role', '') if author else '',
                'lesson_id': r.lesson_id,
                'created_at': _format_local_dt(r.created_at, tz_name),
            })
        return out
    except Exception:
        return []


def resolve_teacher_catalog(actor: User) -> tuple[list[Student], list[SchoolGroup], dict[int, list[int]], bool]:
    admin = is_creator_or_admin(actor)

    if admin:
        students = apply_active_student_user_filter(
            apply_student_qa_filter(
                Student.query.options(joinedload(Student.user)),
                actor=actor,
            )
        ).order_by(Student.name.asc(), Student.student_id.asc()).all()
        groups_q = apply_group_qa_filter(SchoolGroup.query.filter_by(status='active'), actor=actor)
    else:
        allowed_pk_ids = get_student_pk_ids_for_tutor(int(actor.id), include_inactive=False)
        students = apply_active_student_user_filter(
            apply_student_qa_filter(
                Student.query.options(joinedload(Student.user)).filter(Student.student_id.in_(allowed_pk_ids)),
                actor=actor,
            )
        ).order_by(Student.name.asc(), Student.student_id.asc()).all() if allowed_pk_ids else []
        groups_q = apply_group_qa_filter(
            SchoolGroup.query.filter_by(owner_user_id=actor.id, status='active'),
            actor=actor,
        )

    active_student_id_set = {int(s.student_id) for s in students}
    raw_groups = groups_q.order_by(SchoolGroup.title.asc()).all()
    raw_group_ids = [int(g.group_id) for g in raw_groups]

    group_members: dict[int, list[int]] = defaultdict(list)
    if raw_group_ids and active_student_id_set:
        gs_rows = GroupStudent.query.filter(
            GroupStudent.group_id.in_(raw_group_ids),
            GroupStudent.student_id.in_(list(active_student_id_set)),
        ).all()
        for gs in gs_rows:
            if gs.student_id is not None and int(gs.student_id) in active_student_id_set:
                group_members[int(gs.group_id)].append(int(gs.student_id))

    non_empty_groups = [g for g in raw_groups if len(group_members.get(int(g.group_id), [])) > 0]
    return students, non_empty_groups, dict(group_members), admin


def build_analytics_360(
    actor: User,
    *,
    mode: str = 'all',
    group_id: int | None = None,
    student_ids_param: list[int] | None = None,
    period: str = '30d',
    date_from: str | None = None,
    date_to: str | None = None,
    work_type_filter: str | None = None,
) -> dict[str, Any]:
    tz_name = effective_timezone_name(actor)
    all_students, groups, group_members, admin = resolve_teacher_catalog(actor)
    students_by_id: dict[int, Student] = {int(s.student_id): s for s in all_students}
    allowed_id_set = set(students_by_id.keys())

    avatar_pool = collect_existing_avatar_files()

    def _avatar_meta(st: Student) -> tuple[str, str]:
        raw = getattr(getattr(st, 'user', None), 'avatar_url', None)
        safe = resolve_safe_avatar_url(raw, existing_files=avatar_pool, fallback='')
        return safe, make_initials(st.name or (st.user.full_name if getattr(st, 'user', None) else None))

    norm_mode = (mode or 'all').strip().lower()
    if norm_mode not in VALID_MODES:
        norm_mode = 'all'

    selected_group_id: int | None = None
    if norm_mode == 'custom':
        requested = [int(x) for x in (student_ids_param or []) if str(x).isdigit()]
        if requested:
            if not admin:
                forbidden = [x for x in requested if x not in allowed_id_set]
                if forbidden:
                    raise PermissionError('Нет доступа к одному или нескольким выбранным ученикам')
            selected_ids = [x for x in dict.fromkeys(requested) if x in allowed_id_set]
        else:
            selected_ids = []
    elif norm_mode == 'group' and group_id is not None:
        g_obj = db.session.get(SchoolGroup, int(group_id))
        if not g_obj:
            raise PermissionError('Группа не найдена или недоступна')
        if not admin and g_obj.owner_user_id != actor.id:
            raise PermissionError('Нет доступа к выбранной группе')
        selected_group_id = int(group_id)
        selected_ids = [sid for sid in group_members.get(selected_group_id, []) if sid in allowed_id_set]
    else:
        norm_mode = 'all'
        selected_ids = list(students_by_id.keys())

    is_single_student = len(selected_ids) == 1
    single_student = students_by_id.get(selected_ids[0]) if is_single_student else None

    period_key, start_utc, end_utc, date_from_str, date_to_str = _resolve_period_bounds(
        period, date_from, date_to, tz_name
    )

    wt_filter_raw = (work_type_filter or 'all').strip().lower()
    wt_filter = wt_filter_raw if wt_filter_raw in WORK_TYPES else 'all'

    student_group_names: dict[int, list[str]] = defaultdict(list)
    for g in groups:
        for sid in group_members.get(int(g.group_id), []):
            student_group_names[sid].append(g.title)

    # Preload UserProfiles for TG status on dossier cards
    selected_user_ids = [
        int(students_by_id[sid].user_id)
        for sid in selected_ids
        if sid in students_by_id and students_by_id[sid].user_id is not None
    ]
    profiles_by_uid: dict[int, UserProfile] = {}
    if selected_user_ids:
        for prof in UserProfile.query.filter(UserProfile.user_id.in_(selected_user_ids)).all():
            profiles_by_uid[int(prof.user_id)] = prof

    # ---- Lessons (strictly active & scoped) ----
    lessons: list[Lesson] = []
    if selected_ids:
        lq = apply_active_lesson_user_filter(
            apply_lesson_qa_filter(
                Lesson.query.options(joinedload(Lesson.student), joinedload(Lesson.teacher)).filter(
                    Lesson.student_id.in_(selected_ids)
                ),
                actor=actor,
            )
        )
        if not admin:
            lq = lq.filter(or_(Lesson.teacher_id == actor.id, Lesson.teacher_id.is_(None)))
        all_lessons_rows = lq.order_by(Lesson.lesson_date.desc().nullslast(), Lesson.lesson_id.desc()).all()
        lessons = [l for l in all_lessons_rows if _in_range(l.lesson_date, start_utc, end_utc)]

    lesson_ids = [int(l.lesson_id) for l in lessons]

    reschedule_events_by_lesson: dict[int, list[LessonRescheduleEvent]] = defaultdict(list)
    if lesson_ids:
        try:
            for ev in (
                LessonRescheduleEvent.query
                .filter(LessonRescheduleEvent.lesson_id.in_(lesson_ids))
                .order_by(LessonRescheduleEvent.created_at.desc())
                .all()
            ):
                reschedule_events_by_lesson[int(ev.lesson_id)].append(ev)
        except Exception:
            pass

    outcomes_by_lesson: dict[int, LessonOutcome] = {}
    if lesson_ids:
        try:
            for out_obj in LessonOutcome.query.filter(LessonOutcome.lesson_id.in_(lesson_ids)).all():
                outcomes_by_lesson[int(out_obj.lesson_id)] = out_obj
        except Exception:
            pass

    lesson_tasks: list[LessonTask] = []
    lesson_tasks_by_lesson: dict[int, list[LessonTask]] = defaultdict(list)
    if lesson_ids:
        lesson_tasks = (
            LessonTask.query
            .options(joinedload(LessonTask.task))
            .filter(LessonTask.lesson_id.in_(lesson_ids))
            .all()
        )
        for lt in lesson_tasks:
            lesson_tasks_by_lesson[int(lt.lesson_id)].append(lt)

    family_comments = _get_family_comments_for_students(selected_ids, tz_name)
    family_comments_by_lesson: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for fc in family_comments:
        if fc.get('lesson_id'):
            family_comments_by_lesson[int(fc['lesson_id'])].append(fc)

    # Lesson counts & reschedule totals
    now_utc = utc_now()
    lessons_completed = lessons_planned = lessons_cancelled = lessons_missed = lessons_in_progress = 0
    rescheduled_lessons_count = reschedule_events_total = 0

    for l in lessons:
        st = (l.status or 'planned').strip().lower()
        if st == 'completed':
            lessons_completed += 1
        elif st == 'cancelled':
            lessons_cancelled += 1
        elif st in ('missed', 'no_show', 'skipped'):
            lessons_missed += 1
        elif st == 'in_progress':
            lessons_in_progress += 1
        else:
            lessons_planned += 1

        evs = reschedule_events_by_lesson.get(int(l.lesson_id), [])
        if evs:
            rescheduled_lessons_count += 1
            reschedule_events_total += len(evs)
        elif getattr(l, 'is_rescheduled', False):
            rescheduled_lessons_count += 1
            reschedule_events_total += 1

    finished_total = lessons_completed + lessons_cancelled + lessons_missed
    attendance_pct = round((lessons_completed / finished_total) * 100, 1) if finished_total > 0 else 0.0

    # ---- Submissions (SINGLE SOURCE OF TRUTH for KPI, Work Types, and Students Table!) ----
    submissions: list[Submission] = []
    all_student_submissions_for_overdue: list[Submission] = []
    if selected_ids:
        sub_q = (
            Submission.query
            .join(Assignment, Assignment.assignment_id == Submission.assignment_id)
            .options(joinedload(Submission.assignment), joinedload(Submission.student))
            .filter(
                Submission.student_id.in_(selected_ids),
                Assignment.is_active.is_(True),
                Submission.status != 'REVOKED',
            )
        )
        if not admin:
            other_t = aliased(User)
            is_other_t = exists().where(and_(
                other_t.id == Assignment.created_by_id,
                other_t.id != actor.id,
                func.lower(func.coalesce(other_t.role, '')).in_(['tutor', 'teacher']),
            ))
            sub_q = sub_q.filter(or_(Assignment.created_by_id == actor.id, ~is_other_t))
        all_subs = sub_q.all()
        all_student_submissions_for_overdue = all_subs

        for s in all_subs:
            ts = s.graded_at or s.submitted_at or s.updated_at or s.created_at
            if not _in_range(ts, start_utc, end_utc):
                continue
            atype = _normalize_work_type(getattr(s.assignment, 'assignment_type', None))
            if wt_filter != 'all' and atype != wt_filter:
                continue
            submissions.append(s)

    # Load Answers for filtered submissions
    sub_ids = [int(s.submission_id) for s in submissions]
    answers: list[Answer] = []
    if sub_ids:
        answers = (
            Answer.query
            .join(AssignmentTask, AssignmentTask.assignment_task_id == Answer.assignment_task_id)
            .options(
                joinedload(Answer.assignment_task).joinedload(AssignmentTask.task),
                joinedload(Answer.submission).joinedload(Submission.assignment),
            )
            .filter(Answer.submission_id.in_(sub_ids))
            .all()
        )

    # Load AnalyticsEvent for selected student user_ids
    events: list[AnalyticsEvent] = []
    if selected_user_ids:
        ev_q = AnalyticsEvent.query.filter(AnalyticsEvent.user_id.in_(selected_user_ids))
        if start_utc is not None:
            ev_q = ev_q.filter(AnalyticsEvent.timestamp >= start_utc)
        if end_utc is not None:
            ev_q = ev_q.filter(AnalyticsEvent.timestamp <= end_utc)
        events = ev_q.all()

    rematch_due_by_num: dict[int, int] = defaultdict(int)
    if selected_user_ids:
        rq_rows = (
            db.session.query(RematchQueue.task_type, func.count(RematchQueue.id))
            .filter(
                RematchQueue.user_id.in_(selected_user_ids),
                RematchQueue.status == 'pending',
                RematchQueue.task_type.isnot(None),
            )
            .group_by(RematchQueue.task_type)
            .all()
        )
        for tnum, cnt in rq_rows:
            if tnum is not None:
                rematch_due_by_num[int(tnum)] = int(cnt)

    # ---- 4 Work Types Breakdown (STRICTLY consistent with students_table!) ----
    # Assignment-based submissions drive homework/test/exam (and classwork assignments if any);
    # LessonTasks(classwork) drive real classroom task progress separately and honestly!
    type_buckets: dict[str, dict[str, Any]] = {
        wt: {
            'key': wt,
            'label': WORK_TYPE_LABELS[wt],
            'label_long': WORK_TYPE_LABELS_LONG[wt],
            'count_total': 0,
            'count_graded': 0,
            'count_done': 0,
            'count_correct': 0,
            'pct_values': [],
        }
        for wt in WORK_TYPES
    }

    for s in submissions:
        atype = _normalize_work_type(getattr(s.assignment, 'assignment_type', None))
        if not atype or atype not in type_buckets:
            continue
        b = type_buckets[atype]
        b['count_total'] += 1
        if s.status in ('SUBMITTED', 'NEEDS_MANUAL_REVIEW', 'GRADED'):
            b['count_done'] += 1
        if s.status == 'GRADED' and s.percentage is not None:
            b['count_graded'] += 1
            b['pct_values'].append(float(s.percentage))

    # Classwork LessonTasks stats (honest counts including pending rows that have answers!)
    cw_lt_total = cw_lt_done = cw_lt_checked = cw_lt_correct = 0
    for lt in lesson_tasks:
        lt_type = _normalize_work_type(lt.assignment_type or 'homework')
        if lt_type != 'classwork':
            continue
        is_done, is_checked, is_correct = _lesson_task_state(lt)
        cw_lt_total += 1
        if is_done:
            cw_lt_done += 1
        if is_checked:
            cw_lt_checked += 1
            if is_correct:
                cw_lt_correct += 1

    work_types_summary = []
    for wt in WORK_TYPES:
        b = type_buckets[wt]
        if wt == 'classwork' and cw_lt_total > 0:
            # Show classroom tasks honestly: checked accuracy when available, else completion %
            total_cw = cw_lt_total + b['count_total']
            done_cw = cw_lt_done + b['count_done']
            checked_cw = cw_lt_checked + b['count_graded']
            if cw_lt_checked > 0:
                cw_pct_vals = b['pct_values'] + [100.0 if i < cw_lt_correct else 0.0 for i in range(cw_lt_checked)]
                avg_v = round(sum(cw_pct_vals) / len(cw_pct_vals), 1)
                has_data = True
                metric_mode = 'accuracy'
                subtext = f'Верно: {cw_lt_correct}/{cw_lt_checked} · Сдано: {done_cw}/{total_cw}'
                formula = 'Доля верных ответов среди проверенных классных заданий в комнате урока (LessonTasks).'
            else:
                avg_v = round((done_cw / total_cw) * 100, 1) if total_cw > 0 else 0.0
                has_data = done_cw > 0
                metric_mode = 'completion'
                subtext = f'Выполнено: {done_cw}/{total_cw}' + (' · ждут проверки' if done_cw > 0 else '')
                formula = 'Процент классных заданий (LessonTasks) с внесённым ответом/решением из всех выданных на уроках.'
            work_types_summary.append({
                'key': wt,
                'label': b['label'],
                'label_long': b['label_long'],
                'count_total': total_cw,
                'count_graded': checked_cw,
                'count_done': done_cw,
                'avg_pct': avg_v,
                'has_data': has_data,
                'metric_mode': metric_mode,
                'subtext': subtext,
                'formula': formula,
            })
        else:
            vals = b['pct_values']
            avg_v = round(sum(vals) / len(vals), 1) if vals else 0.0
            has_data = len(vals) > 0
            subtext = f'Проверено: {b["count_graded"]} из {b["count_total"]}' if b['count_total'] > 0 else 'Работ не выдавалось'
            work_types_summary.append({
                'key': wt,
                'label': b['label'],
                'label_long': b['label_long'],
                'count_total': b['count_total'],
                'count_graded': b['count_graded'],
                'count_done': b['count_done'],
                'avg_pct': avg_v,
                'has_data': has_data,
                'metric_mode': 'accuracy',
                'subtext': subtext,
                'formula': f'Средний % по проверенным работам типа «{b["label_long"]}» (без архивных и отозванных).',
            })

    # Overall average score (strictly from graded Submissions in the same filtered dataset)
    graded_subs = [s for s in submissions if s.status == 'GRADED' and s.percentage is not None]
    submitted_subs = [s for s in submissions if s.status in {'GRADED', 'SUBMITTED', 'NEEDS_MANUAL_REVIEW'}]
    avg_score = round(sum(float(s.percentage) for s in graded_subs) / len(graded_subs), 1) if graded_subs else 0.0

    # Homework on-time % (explicit counts: on_time vs late vs currently overdue)
    hw_submitted = [
        s for s in submitted_subs
        if _normalize_work_type(getattr(s.assignment, 'assignment_type', None)) == 'homework'
    ]
    basis_for_ontime = hw_submitted if hw_submitted else submitted_subs
    on_time_cnt = sum(1 for s in basis_for_ontime if not getattr(s, 'is_late', False))
    late_cnt = len(basis_for_ontime) - on_time_cnt
    hw_on_time_pct = round((on_time_cnt / len(basis_for_ontime)) * 100, 1) if basis_for_ontime else 0.0

    # Overdue right now (open past-deadline submissions)
    overdue_by_student: dict[int, int] = defaultdict(int)
    for s in all_student_submissions_for_overdue:
        deadline_aware = _to_utc_aware(getattr(s.assignment, 'deadline', None))
        if deadline_aware and deadline_aware < now_utc and s.status in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED'}:
            overdue_by_student[int(s.student_id)] += 1
    current_overdue_total = sum(overdue_by_student.values())

    debtors = []
    for sid in selected_ids:
        ov = overdue_by_student.get(sid, 0)
        if not ov:
            continue
        st = students_by_id.get(sid)
        if not st:
            continue
        av_url, initials = _avatar_meta(st)
        debtors.append({
            'student_id': sid,
            'name': st.name or f'Ученик #{sid}',
            'group_name': ', '.join(student_group_names.get(sid, [])) or 'Индивидуально',
            'overdue_count': ov,
            'avatar_url': av_url,
            'initials': initials,
        })
    debtors.sort(key=lambda d: (-d['overdue_count'], d['name']))
    debtors_top = debtors[:10]

    # ---- Task Number Matrix (Answers + LessonTasks + AnalyticsEvent) ----
    matrix_map: dict[int, dict[str, Any]] = {}
    seen_answer_event_keys: set[tuple[int, int]] = set()

    def _touch_num(num: int, is_correct: bool, wt: str | None, ts: Any) -> None:
        if num <= 0 or num > 100:
            return
        entry = matrix_map.get(num)
        if entry is None:
            entry = {
                'task_number': num,
                'total': 0,
                'correct': 0,
                'by_type': {k: {'total': 0, 'correct': 0} for k in WORK_TYPES},
                'last_seen': None,
            }
            matrix_map[num] = entry
        entry['total'] += 1
        if is_correct:
            entry['correct'] += 1
        if wt in entry['by_type']:
            entry['by_type'][wt]['total'] += 1
            if is_correct:
                entry['by_type'][wt]['correct'] += 1
        aware_ts = _to_utc_aware(ts)
        if aware_ts and (entry['last_seen'] is None or aware_ts > entry['last_seen']):
            entry['last_seen'] = aware_ts

    for ans in answers:
        if ans.is_correct is None:
            continue
        at = ans.assignment_task
        task_obj = at.task if at else None
        num = int(getattr(task_obj, 'task_number', 0) or 0) if task_obj else 0
        if not num:
            continue
        sub = ans.submission
        wt = _normalize_work_type(getattr(getattr(sub, 'assignment', None), 'assignment_type', None))
        if wt_filter != 'all' and wt != wt_filter:
            continue
        _touch_num(num, bool(ans.is_correct), wt, ans.reviewed_at or ans.updated_at or ans.created_at)
        seen_answer_event_keys.add((int(ans.answer_id), num))

    for lt in lesson_tasks:
        is_done, is_checked, is_correct = _lesson_task_state(lt)
        if not is_checked:
            continue
        task_obj = lt.task
        num = int(getattr(task_obj, 'task_number', 0) or 0) if task_obj else 0
        if not num:
            continue
        wt = _normalize_work_type(lt.assignment_type or 'homework')
        if wt_filter != 'all' and wt != wt_filter:
            continue
        _touch_num(num, is_correct, wt, lt.date_assigned)

    if wt_filter == 'all':
        for ev in events:
            if ev.answer_id is not None and ev.task_type is not None:
                if (int(ev.answer_id), int(ev.task_type)) in seen_answer_event_keys:
                    continue
            tnum = int(ev.task_type or 0)
            if not tnum:
                continue
            _touch_num(tnum, bool(ev.is_correct), None, ev.timestamp)

    task_matrix = []
    problem_topics = []
    strong_topics = []
    for num in sorted(matrix_map.keys()):
        e = matrix_map[num]
        total, correct = e['total'], e['correct']
        pct = round((correct / total) * 100, 1) if total > 0 else 0.0
        if pct >= 75:
            status_key, status_label = 'strong', 'Сильно'
        elif pct >= 50:
            status_key, status_label = 'working', 'В работе'
        else:
            status_key, status_label = 'gap', 'Пробел'

        by_type_fmt = {}
        for wt in WORK_TYPES:
            bt = e['by_type'][wt]
            by_type_fmt[wt] = {
                'total': bt['total'],
                'correct': bt['correct'],
                'pct': round((bt['correct'] / bt['total']) * 100) if bt['total'] > 0 else None,
            }

        row_item = {
            'task_number': num,
            'label': f'№{num}',
            'total': total,
            'correct': correct,
            'pct': pct,
            'status': status_key,
            'status_label': status_label,
            'by_type': by_type_fmt,
            'last_seen': _format_local_date(e['last_seen'], tz_name) if e['last_seen'] else '—',
            'rematch_due': rematch_due_by_num.get(num, 0),
        }
        task_matrix.append(row_item)
        # Transparent rule: problem = success < 65% with >= 2 attempts (or < 50% with 1 attempt)
        if (total >= 2 and pct < 65) or (total == 1 and pct < 50):
            problem_topics.append(row_item)
        elif status_key == 'strong':
            strong_topics.append(row_item)

    problem_topics.sort(key=lambda r: (r['pct'], -r['total']))
    strong_topics.sort(key=lambda r: (-r['pct'], -r['total']))

    # ---- Checkpoints ----
    checkpoints = []
    if selected_ids:
        cp_rows = (
            StudentDiagnosticCheckpoint.query
            .options(
                joinedload(StudentDiagnosticCheckpoint.student),
                joinedload(StudentDiagnosticCheckpoint.created_by),
                joinedload(StudentDiagnosticCheckpoint.course),
                joinedload(StudentDiagnosticCheckpoint.links).joinedload(DiagnosticCheckpointLink.assignment),
            )
            .filter(StudentDiagnosticCheckpoint.student_id.in_(selected_ids))
            .order_by(StudentDiagnosticCheckpoint.created_at.desc(), StudentDiagnosticCheckpoint.checkpoint_id.desc())
            .all()
        )
        for cp in cp_rows:
            if not _in_range(cp.created_at, start_utc, end_utc):
                continue
            links_out = [
                {
                    'id': lk.id,
                    'assignment_id': lk.assignment_id,
                    'assignment_title': lk.assignment.title if lk.assignment else None,
                    'task_id': lk.task_id,
                    'lesson_id': lk.lesson_id,
                    'gradebook_entry_id': lk.gradebook_entry_id,
                    'task_number': lk.task_number,
                }
                for lk in (cp.links or [])
            ]
            pct_val = (
                round((float(cp.score_value) / float(cp.max_score)) * 100, 1)
                if cp.score_value is not None and cp.max_score and float(cp.max_score) > 0
                else None
            )
            checkpoints.append({
                'checkpoint_id': cp.checkpoint_id,
                'student_id': cp.student_id,
                'student_name': cp.student.name if cp.student else f'Ученик #{cp.student_id}',
                'kind': cp.kind or 'checkpoint',
                'title': cp.title or ('Входная диагностика' if cp.kind == 'baseline' else 'Контрольная точка'),
                'course_id': cp.course_id,
                'course_title': cp.course.title if cp.course else None,
                'target_score': cp.target_score,
                'predicted_score': cp.predicted_score,
                'score_value': cp.score_value,
                'max_score': cp.max_score,
                'pct': pct_val,
                'grade_text': cp.grade_text or '',
                'teacher_comment': cp.teacher_comment or cp.note or '',
                'note': cp.note or '',
                'created_by_user_id': cp.created_by_user_id,
                'created_by_name': (cp.created_by.full_name or cp.created_by.username) if cp.created_by else 'Система',
                'can_edit': bool(admin or cp.created_by_user_id == actor.id),
                'created_at': _format_local_dt(cp.created_at, tz_name),
                'created_date_iso': (
                    _to_utc_aware(cp.created_at).astimezone(ZoneInfo(tz_name)).date().isoformat()
                    if _to_utc_aware(cp.created_at) else ''
                ),
                'links': links_out,
                'has_gradebook': any(l.get('gradebook_entry_id') for l in links_out),
            })

    # ---- Dynamics Timeline (with rich tooltip payload!) ----
    timeline_points = []
    for s in graded_subs:
        ts = _to_utc_aware(s.graded_at or s.submitted_at or s.created_at)
        if not ts:
            continue
        atype = _normalize_work_type(getattr(s.assignment, 'assignment_type', None)) or 'homework'
        timeline_points.append({
            'ts': ts.isoformat(),
            'date_label': _format_local_dt(ts, tz_name, '%d.%m'),
            'full_date': _format_local_dt(ts, tz_name, '%d.%m.%Y'),
            'val': round(float(s.percentage or 0), 1),
            'score': s.total_score,
            'max_score': s.max_score,
            'kind': atype,
            'kind_label': WORK_TYPE_LABELS_LONG.get(atype, atype),
            'title': s.assignment.title if s.assignment else 'Работа',
            'student_name': s.student.name if s.student else '',
        })
    for cp in checkpoints:
        if cp['pct'] is not None and cp['created_date_iso']:
            try:
                cp_dt = datetime.fromisoformat(cp['created_date_iso']).replace(tzinfo=timezone.utc)
            except Exception:
                cp_dt = None
            if cp_dt:
                timeline_points.append({
                    'ts': cp_dt.isoformat(),
                    'date_label': cp_dt.strftime('%d.%m'),
                    'full_date': cp['created_at'],
                    'val': cp['pct'],
                    'score': cp['score_value'],
                    'max_score': cp['max_score'],
                    'kind': 'checkpoint',
                    'kind_label': 'Контрольная точка',
                    'title': cp['title'],
                    'student_name': cp['student_name'],
                })
    timeline_points.sort(key=lambda p: p['ts'])

    # ---- Per-Student Summary Table (IDENTICAL counts to submissions!) ----
    subs_by_student: dict[int, list[Submission]] = defaultdict(list)
    for s in submissions:
        subs_by_student[int(s.student_id)].append(s)
    lessons_by_student: dict[int, list[Lesson]] = defaultdict(list)
    for l in lessons:
        if l.student_id is not None:
            lessons_by_student[int(l.student_id)].append(l)

    students_table = []
    for sid in selected_ids:
        st = students_by_id.get(sid)
        if not st:
            continue
        st_subs = subs_by_student.get(sid, [])
        st_graded = [s for s in st_subs if s.status == 'GRADED' and s.percentage is not None]
        st_avg = round(sum(float(s.percentage) for s in st_graded) / len(st_graded), 1) if st_graded else None
        st_lessons = lessons_by_student.get(sid, [])
        st_completed = sum(1 for l in st_lessons if (l.status or '').lower() == 'completed')
        st_resch = sum(1 for l in st_lessons if reschedule_events_by_lesson.get(int(l.lesson_id)) or getattr(l, 'is_rescheduled', False))
        av_url, initials = _avatar_meta(st)
        students_table.append({
            'student_id': sid,
            'name': st.name or f'Ученик #{sid}',
            'group_name': ', '.join(student_group_names.get(sid, [])) or 'Индивидуально',
            'avatar_url': av_url,
            'initials': initials,
            'avg_score': st_avg,
            'graded_count': len(st_graded),
            'total_works': len(st_subs),
            'overdue_count': overdue_by_student.get(sid, 0),
            'lessons_completed': st_completed,
            'lessons_rescheduled': st_resch,
            'target_score': st.target_score,
        })

    # ---- Full Lesson History (with REAL LessonOutcome + Lessons.notes + review_summaries + classwork tasks!) ----
    lesson_history = []
    lesson_notes_feed = []
    for l in lessons[:200]:
        st = l.student or (students_by_id.get(int(l.student_id)) if l.student_id else None)
        st_name = st.name if st else 'Ученик'
        evs = reschedule_events_by_lesson.get(int(l.lesson_id), [])
        ev_payload = [
            {
                'old_date': _format_local_dt(ev.old_date, tz_name),
                'new_date': _format_local_dt(ev.new_date, tz_name),
                'initiated_by_role': ev.initiated_by_role or 'teacher',
                'reason': ev.reason or '',
                'created_at': _format_local_dt(ev.created_at, tz_name),
            }
            for ev in evs
        ]

        l_tasks = lesson_tasks_by_lesson.get(int(l.lesson_id), [])
        cw_items = []
        cw_total = cw_done = cw_checked = cw_correct = 0
        for lt in l_tasks:
            lt_type = _normalize_work_type(lt.assignment_type or 'homework')
            if lt_type != 'classwork':
                continue
            is_done, is_checked, is_correct = _lesson_task_state(lt)
            cw_total += 1
            if is_done:
                cw_done += 1
            if is_checked:
                cw_checked += 1
                if is_correct:
                    cw_correct += 1
            t_obj = lt.task
            cw_items.append({
                'lesson_task_id': lt.lesson_task_id,
                'task_id': lt.task_id,
                'task_number': int(t_obj.task_number) if t_obj and t_obj.task_number else None,
                'status': (lt.status or 'pending').lower(),
                'is_done': is_done,
                'is_checked': is_checked,
                'is_correct': is_correct if is_checked else None,
                'has_answer': bool((lt.student_answer or '').strip() or (lt.student_submission or '').strip()),
                'teacher_comment': lt.teacher_comment or '',
            })

        cw_label = _format_classwork_label(cw_total, cw_done, cw_checked, cw_correct)

        out_obj = outcomes_by_lesson.get(int(l.lesson_id))
        covered_list = _covered_to_text(getattr(out_obj, 'covered', None)) if out_obj else []
        mastery_raw = (getattr(out_obj, 'mastery', None) or '').strip().lower() if out_obj else ''
        outcome_teacher_note = (getattr(out_obj, 'teacher_note', None) or '').strip() if out_obj else ''
        next_action = (getattr(out_obj, 'next_action', None) or '').strip() if out_obj else ''
        comp_score = getattr(out_obj, 'comprehension_score', None) if out_obj else None
        indep_level = (getattr(out_obj, 'independence_level', None) or '').strip() if out_obj else ''
        pacing = (getattr(out_obj, 'pacing', None) or '').strip() if out_obj else ''
        hw_assigned = bool(getattr(out_obj, 'homework_assigned', False)) if out_obj else False

        lesson_notes = (l.notes or '').strip()
        hw_result_notes = (l.homework_result_notes or '').strip()
        hw_text = (l.homework or '').strip()
        hw_status = (l.homework_status or '').strip()
        hw_pct = l.homework_result_percent
        review_sum_text = _review_summary_text(l.review_summaries)
        lesson_fc = family_comments_by_lesson.get(int(l.lesson_id), [])

        has_outcome = bool(
            out_obj and (covered_list or outcome_teacher_note or mastery_raw or next_action or comp_score)
        ) or bool(lesson_notes or hw_result_notes or review_sum_text)

        # Crisp 1-2 line preview for table cell
        preview_parts = []
        if covered_list:
            preview_parts.append('Пройдено: ' + ', '.join(covered_list[:3]))
        if outcome_teacher_note:
            preview_parts.append(outcome_teacher_note[:160])
        elif lesson_notes:
            preview_parts.append(lesson_notes[:160])
        if hw_result_notes:
            preview_parts.append('ДЗ: ' + hw_result_notes[:120])
        elif review_sum_text:
            preview_parts.append(review_sum_text[:120])
        elif hw_pct is not None:
            preview_parts.append(f'ДЗ на уроке: {hw_pct}%')
        outcome_preview = ' · '.join(preview_parts)

        lesson_entry = {
            'lesson_id': l.lesson_id,
            'student_id': l.student_id,
            'student_name': st_name,
            'date_formatted': _format_local_dt(l.lesson_date, tz_name),
            'topic': l.topic or 'Занятие',
            'duration': int(l.duration or 60),
            'status': (l.status or 'planned').lower(),
            'is_rescheduled': bool(evs or getattr(l, 'is_rescheduled', False)),
            'reschedule_count': len(evs) if evs else (1 if getattr(l, 'is_rescheduled', False) else 0),
            'reschedule_events': ev_payload,
            'classwork_total': cw_total,
            'classwork_done': cw_done,
            'classwork_checked': cw_checked,
            'classwork_correct': cw_correct,
            'classwork_label': cw_label,
            'classwork_items': cw_items,
            'has_outcome': has_outcome,
            'outcome_preview': outcome_preview,
            'outcome_detail': {
                'covered': covered_list,
                'covered_text': ', '.join(covered_list),
                'mastery': mastery_raw,
                'mastery_label': MASTERY_LABELS.get(mastery_raw, mastery_raw) if mastery_raw else '',
                'comprehension_score': comp_score,
                'independence_level': indep_level,
                'pacing': pacing,
                'next_action': next_action,
                'homework_assigned': hw_assigned,
                'teacher_note': outcome_teacher_note,
                'lesson_notes': lesson_notes,
                'homework': hw_text,
                'homework_status': hw_status if hw_status and hw_status != 'not_assigned' else '',
                'homework_result_percent': hw_pct,
                'homework_result_notes': hw_result_notes,
                'review_summary_text': review_sum_text,
                'family_comments': lesson_fc,
            },
        }
        lesson_history.append(lesson_entry)

        if has_outcome:
            lesson_notes_feed.append({
                'lesson_id': l.lesson_id,
                'student_id': l.student_id,
                'student_name': st_name,
                'date_formatted': lesson_entry['date_formatted'],
                'topic': lesson_entry['topic'],
                'covered_text': ', '.join(covered_list),
                'mastery_label': MASTERY_LABELS.get(mastery_raw, mastery_raw) if mastery_raw else '',
                'comprehension_score': comp_score,
                'teacher_note': outcome_teacher_note,
                'lesson_notes': lesson_notes,
                'hw_result_notes': hw_result_notes,
                'review_summary_text': review_sum_text,
            })

    # ---- 360° Dossier: TeacherStudentNote + historical Student.notes + lesson feed + student card ----
    private_notes = []
    if selected_ids:
        try:
            nq = (
                TeacherStudentNote.query
                .options(joinedload(TeacherStudentNote.student))
                .filter(TeacherStudentNote.student_id.in_(selected_ids))
            )
            if not admin:
                nq = nq.filter(TeacherStudentNote.teacher_id == actor.id)
            for n in nq.order_by(TeacherStudentNote.updated_at.desc(), TeacherStudentNote.id.desc()).limit(100).all():
                if (n.notes or '').strip():
                    private_notes.append({
                        'id': n.id,
                        'source': 'teacher_note',
                        'source_label': 'Рабочая заметка',
                        'student_id': n.student_id,
                        'student_name': n.student.name if n.student else f'Ученик #{n.student_id}',
                        'body': n.notes.strip(),
                        'updated_at': _format_local_dt(n.updated_at, tz_name),
                    })
        except Exception as exc:
            logger.warning('Failed to load TeacherStudentNote: %s', exc)

        # Include historical Students.notes so existing notes are NEVER hidden!
        for sid in selected_ids:
            st = students_by_id.get(sid)
            if st and (st.notes or '').strip():
                private_notes.append({
                    'id': f'legacy-{sid}',
                    'source': 'student_notes',
                    'source_label': 'Заметка из карточки ученика',
                    'student_id': sid,
                    'student_name': st.name or f'Ученик #{sid}',
                    'body': st.notes.strip(),
                    'updated_at': _format_local_dt(st.updated_at, tz_name),
                })

    # Single-student rich context card
    single_student_payload = None
    if single_student:
        u_obj = getattr(single_student, 'user', None)
        prof = profiles_by_uid.get(int(single_student.user_id)) if single_student.user_id else None
        if prof and prof.telegram_chat_id:
            tg_state, tg_label = 'linked', 'Telegram привязан'
        elif prof and prof.telegram_id:
            tg_state, tg_label = 'pending', 'Указан без бота'
        else:
            tg_state, tg_label = 'none', 'Telegram не привязан'
        av_url, initials = _avatar_meta(single_student)
        single_student_payload = {
            'student_id': int(single_student.student_id),
            'name': single_student.name or (u_obj.full_name if u_obj else f'Ученик #{single_student.student_id}'),
            'avatar_url': av_url,
            'initials': initials,
            'target_score': single_student.target_score,
            'diagnostic_level': single_student.diagnostic_level,
            'lessons_balance': int(single_student.lessons_balance or 0),
            'school_class': single_student.school_class,
            'programming_language': single_student.programming_language,
            'goal_text': single_student.goal_text or '',
            'group_names': student_group_names.get(int(single_student.student_id), []),
            'tg_state': tg_state,
            'tg_label': tg_label,
            'profile_url': f'/student/{single_student.student_id}/info',
            'schedule_url': f'/schedule?student_id={single_student.student_id}',
            'assign_url': f'/assignments/create?student_id={single_student.student_id}',
            'gradebook_url': f'/student/{single_student.student_id}/gradebook',
        }

    # Works registry (sorted newest first, same dataset as KPI!)
    works_registry = []
    for s in sorted(
        submissions,
        key=lambda x: _to_utc_aware(x.graded_at or x.submitted_at or x.created_at) or datetime.min.replace(tzinfo=timezone.utc),
        reverse=True,
    )[:150]:
        asg = s.assignment
        atype = _normalize_work_type(getattr(asg, 'assignment_type', None)) or 'homework'
        works_registry.append({
            'submission_id': s.submission_id,
            'assignment_id': s.assignment_id,
            'student_id': s.student_id,
            'student_name': s.student.name if s.student else f'Ученик #{s.student_id}',
            'title': asg.title if asg else f'Работа #{s.assignment_id}',
            'work_type': atype,
            'work_type_label': WORK_TYPE_LABELS.get(atype, atype),
            'status': s.status,
            'score': s.total_score,
            'max_score': s.max_score,
            'percentage': round(float(s.percentage), 1) if s.percentage is not None else None,
            'is_late': bool(getattr(s, 'is_late', False)),
            'date_label': _format_local_dt(s.graded_at or s.submitted_at or s.created_at, tz_name),
            'review_url': f'/submissions/{s.submission_id}/grade',
        })

    available_assignments = []
    if selected_ids:
        aq = (
            Assignment.query
            .join(Submission, Submission.assignment_id == Assignment.assignment_id)
            .filter(Submission.student_id.in_(selected_ids), Assignment.is_active.is_(True))
            .distinct()
            .order_by(Assignment.created_at.desc())
            .limit(80)
            .all()
        )
        for a in aq:
            atype = _normalize_work_type(a.assignment_type) or a.assignment_type
            available_assignments.append({
                'assignment_id': a.assignment_id,
                'title': a.title,
                'work_type': atype,
                'work_type_label': WORK_TYPE_LABELS.get(atype, atype),
            })

    courses_list = [
        {'id': c.id, 'title': c.title}
        for c in Course.query.filter_by(is_active=True).order_by(Course.title.asc()).limit(50).all()
    ]

    catalog_students = []
    for st in all_students:
        av_url, initials = _avatar_meta(st)
        catalog_students.append({
            'student_id': int(st.student_id),
            'name': st.name or f'Ученик #{st.student_id}',
            'group_names': student_group_names.get(int(st.student_id), []),
            'avatar_url': av_url,
            'initials': initials,
            'target_score': st.target_score,
        })

    catalog_groups = [
        {
            'group_id': int(g.group_id),
            'title': g.title,
            'subject': g.subject or '',
            'students_count': len(group_members.get(int(g.group_id), [])),
        }
        for g in groups
    ]

    problem_labels_str = ', '.join(t['label'] for t in problem_topics[:6]) if problem_topics else 'нет'
    kpi_explanations = {
        'attendance': {
            'formula': 'Проведено / (Проведено + Отменено + Пропуски) × 100%',
            'breakdown': f'Проведено: {lessons_completed} из {finished_total} · Отменено: {lessons_cancelled + lessons_missed} · Перенесено: {rescheduled_lessons_count}',
        },
        'avg_score': {
            'formula': 'Среднее значение % по проверенным работам (GRADED) за выбранный период. Исключены архивные работы и отозванные сдачи.',
            'breakdown': f'Проверено: {len(graded_subs)} из {len(submissions)} работ в выборке',
        },
        'hw_on_time': {
            'formula': 'Сдано до дедлайна / Все сданные ДЗ за период × 100%. Текущие просрочки считаются отдельно по открытым работам.',
            'breakdown': f'{on_time_cnt} из {len(basis_for_ontime)} до дедлайна · с опозданием: {late_cnt} · сейчас просрочено: {current_overdue_total}',
        },
        'problem_topics': {
            'formula': 'Номера экзамена с успехом < 65% (при ≥ 2 попытках) или < 50% (при 1 попытке). Источники: Answers, проверенные LessonTasks и analytics_events.',
            'breakdown': f'Слабые номера: {problem_labels_str}',
        },
    }

    return {
        'mode': norm_mode,
        'selected_group_id': selected_group_id,
        'selected_student_ids': selected_ids,
        'is_single_student': is_single_student,
        'single_student': single_student_payload,
        'period': period_key,
        'date_from': date_from_str,
        'date_to': date_to_str,
        'work_type': wt_filter,
        'timezone': tz_name,
        'kpi': {
            'selected_students_count': len(selected_ids),
            'avg_score': avg_score,
            'graded_works_count': len(graded_subs),
            'total_works_count': len(submissions),
            'hw_on_time_pct': hw_on_time_pct,
            'hw_on_time_count': on_time_cnt,
            'hw_late_count': late_cnt,
            'hw_submitted_basis_count': len(basis_for_ontime),
            'current_overdue_total': current_overdue_total,
            'problem_topics_count': len(problem_topics),
            'problem_labels': [t['label'] for t in problem_topics[:8]],
            'attendance_pct': attendance_pct,
            'lessons_completed': lessons_completed,
            'lessons_finished_total': finished_total,
            'lessons_planned': lessons_planned,
            'lessons_cancelled': lessons_cancelled,
            'lessons_missed': lessons_missed,
            'lessons_in_progress': lessons_in_progress,
            'lessons_rescheduled': rescheduled_lessons_count,
            'reschedule_events_total': reschedule_events_total,
            'debtors_count': len(debtors),
            'classwork_total': cw_lt_total,
            'classwork_done': cw_lt_done,
            'classwork_checked': cw_lt_checked,
            'classwork_correct': cw_lt_correct,
        },
        'kpi_explanations': kpi_explanations,
        'work_types_summary': work_types_summary,
        'timeline': timeline_points,
        'students_table': students_table,
        'debtors': debtors_top,
        'task_matrix': task_matrix,
        'problem_topics': problem_topics[:16],
        'strong_topics': strong_topics[:8],
        'checkpoints': checkpoints,
        'lesson_history': lesson_history,
        'lesson_notes_feed': lesson_notes_feed[:50],
        'private_notes': private_notes,
        'family_comments': family_comments,
        'works_registry': works_registry,
        'catalog': {
            'students': catalog_students,
            'groups': catalog_groups,
            'courses': courses_list,
            'assignments': available_assignments,
        },
    }


def build_parent_report(
    actor: User,
    *,
    student_ids: list[int],
    period: str = '30d',
    date_from: str | None = None,
    date_to: str | None = None,
    work_type_filter: str | None = None,
) -> dict[str, Any]:
    """Family-safe report. NEVER includes private notes, Student.notes, Lesson.notes, or LessonOutcome.teacher_note."""
    data = build_analytics_360(
        actor,
        mode='custom',
        student_ids_param=student_ids,
        period=period,
        date_from=date_from,
        date_to=date_to,
        work_type_filter=work_type_filter,
    )
    names = [s['name'] for s in data['students_table']]
    period_labels = {
        '7d': 'за последние 7 дней',
        '30d': 'за последние 30 дней',
        'month': 'за текущий месяц',
        'year': 'за учебный год',
        'all': 'за всё время',
        'custom': f"за период {data['date_from'] or '…'} — {data['date_to'] or '…'}",
    }
    period_text = period_labels.get(data['period'], '')
    kpi = data['kpi']

    lines = [
        f"Отчёт по обучению: {', '.join(names) or 'ученик'}",
        f"Период: {period_text}",
        '',
        f"Посещаемость: {kpi['attendance_pct']}% (проведено {kpi['lessons_completed']} из {kpi['lessons_finished_total']})",
        f"Перенесено уроков: {kpi['lessons_rescheduled']} | Отменено: {kpi['lessons_cancelled']}",
        f"Средний результат по проверенным работам: {kpi['avg_score']}% ({kpi['graded_works_count']} из {kpi['total_works_count']})",
        f"Сдача ДЗ в срок: {kpi['hw_on_time_pct']}% ({kpi['hw_on_time_count']} из {kpi['hw_submitted_basis_count']} до дедлайна)",
        '',
        'Результаты по типам работ:',
    ]
    for wt in data['work_types_summary']:
        if wt['has_data']:
            lines.append(f"• {wt['label_long']}: {wt['avg_pct']}% ({wt['subtext']})")
        elif wt['count_total'] > 0:
            lines.append(f"• {wt['label_long']}: {wt['subtext']}")

    if data['strong_topics']:
        lines.append('')
        lines.append('Сильные номера: ' + ', '.join(f"{t['label']} ({t['pct']}%)" for t in data['strong_topics'][:5]))
    if data['problem_topics']:
        lines.append('Требуют отработки: ' + ', '.join(f"{t['label']} ({t['pct']}%)" for t in data['problem_topics'][:5]))

    if data['checkpoints']:
        lines.append('')
        lines.append('Контрольные точки:')
        for cp in data['checkpoints'][:5]:
            score_part = ''
            if cp['score_value'] is not None and cp['max_score']:
                score_part = f" — {cp['score_value']:g}/{cp['max_score']:g}"
            elif cp['grade_text']:
                score_part = f" — {cp['grade_text']}"
            lines.append(f"• {cp['title']} ({cp['created_at']}){score_part}")

    return {
        'title': f"Отчёт для родителя: {', '.join(names) or 'Выборка'}",
        'period_label': period_text,
        'students': [
            {
                'student_id': s['student_id'],
                'name': s['name'],
                'avg_score': s['avg_score'],
                'lessons_completed': s['lessons_completed'],
                'lessons_rescheduled': s['lessons_rescheduled'],
                'overdue_count': s['overdue_count'],
            }
            for s in data['students_table']
        ],
        'kpi': kpi,
        'work_types_summary': data['work_types_summary'],
        'strong_topics': data['strong_topics'][:6],
        'problem_topics': data['problem_topics'][:6],
        'checkpoints': [
            {
                'title': cp['title'],
                'student_name': cp['student_name'],
                'created_at': cp['created_at'],
                'score_value': cp['score_value'],
                'max_score': cp['max_score'],
                'grade_text': cp['grade_text'],
                'predicted_score': cp['predicted_score'],
                'comment': cp['teacher_comment'],
            }
            for cp in data['checkpoints'][:10]
        ],
        'telegram_text': '\n'.join(lines),
    }


def render_parent_report_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=';')
    writer.writerow(['Отчёт', report.get('title', '')])
    writer.writerow(['Период', report.get('period_label', '')])
    writer.writerow([])
    writer.writerow(['Ученик', 'Средний %', 'Проведено уроков', 'Перенесено', 'Просроченных ДЗ'])
    for s in report.get('students', []):
        writer.writerow([
            s.get('name', ''),
            s.get('avg_score', ''),
            s.get('lessons_completed', 0),
            s.get('lessons_rescheduled', 0),
            s.get('overdue_count', 0),
        ])
    writer.writerow([])
    writer.writerow(['Тип работы', 'Значение %', 'Расшифровка'])
    for wt in report.get('work_types_summary', []):
        writer.writerow([wt.get('label_long', ''), wt.get('avg_pct', ''), wt.get('subtext', '')])
    writer.writerow([])
    writer.writerow(['Контрольная точка', 'Ученик', 'Дата', 'Балл', 'Макс', 'Оценка', 'Прогноз'])
    for cp in report.get('checkpoints', []):
        writer.writerow([
            cp.get('title', ''),
            cp.get('student_name', ''),
            cp.get('created_at', ''),
            cp.get('score_value', ''),
            cp.get('max_score', ''),
            cp.get('grade_text', ''),
            cp.get('predicted_score', ''),
        ])
    return '\ufeff' + buf.getvalue()
