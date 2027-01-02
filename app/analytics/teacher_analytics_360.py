"""Analytics Center 360° aggregation service (v3.50.4).

Upgrades over v3.50.3:
- Strict source separation: AnalyticsEvent rows linked to submission_id/answer_id or with
  homework/assignment/exam/test/classwork/manual/teacher_grade modes are NEVER counted as
  trainer attempts and NEVER double-counted on top of Answers
- Only genuine unlinked trainer modes (trainer/smart_trainer/practice/rematch/blitz) contribute
  to trainer_count / trainer_events, resolving task_number from Tasks before ev.task_type
- Exact deep-links in matrix-detail: pass assignment_task_id to /task-workspace/ so clicking
  "Открыть" opens the exact clicked task instead of resetting to task #1
- Concise task_topic snippet in matrix-detail items so mislabeled DB tasks are recognizable
"""
from __future__ import annotations

import csv
import html as _html
import io
import logging
import re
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
    TeacherStudentNoteItem,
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
PERIOD_LABELS_SHORT = {
    '7d': '7 дней',
    '30d': '30 дней',
    'month': 'Текущий месяц',
    'year': 'Учебный год',
    'all': 'Всё время',
    'custom': 'Свой диапазон',
}
VALID_PERIODS = ('7d', '30d', 'month', 'year', 'all', 'custom')
VALID_MODES = ('all', 'group', 'custom')
OPEN_SUBMISSION_STATUSES = ('ASSIGNED', 'IN_PROGRESS', 'SUBMITTED', 'NEEDS_MANUAL_REVIEW', 'RETURNED')
INTERNAL_REVIEW_SUMMARY_KEYS = {'task_provenance', 'room_state', 'meta', 'debug', 'version'}
GENUINE_TRAINER_MODES = frozenset({'trainer', 'smart_trainer', 'practice', 'rematch', 'blitz'})

_STUDIO_OUTCOME_PREFIX = 'Итог индивидуального урока:'
_HTML_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')


def _is_genuine_trainer_event(ev: AnalyticsEvent) -> bool:
    """Return True ONLY for unlinked genuine trainer/practice attempts (never homework/grade/manual)."""
    if getattr(ev, 'submission_id', None) is not None or getattr(ev, 'answer_id', None) is not None:
        return False
    mode = (getattr(ev, 'mode', None) or '').strip().lower()
    return mode in GENUINE_TRAINER_MODES


def _task_topic_hint(task_obj: Tasks | None, max_len: int = 84) -> str:
    """Return concise human-readable topic/title snippet for a task (no HTML/PII, zero extra SQL)."""
    if task_obj is None:
        return ''
    proto = (getattr(task_obj, 'source_prototype', None) or '').strip()
    if proto:
        return proto[:max_len]
    raw_html = getattr(task_obj, 'content_html', None) or ''
    if not raw_html:
        return ''
    plain = _WS_RE.sub(' ', _html.unescape(_HTML_TAG_RE.sub(' ', str(raw_html)))).strip()
    if not plain:
        return ''
    if len(plain) <= max_len:
        return plain
    return plain[:max_len - 1].rstrip() + '…'


def _submission_task_review_url(submission_id: int | None, assignment_task_id: int | None) -> str:
    """Build exact deep-link to review a specific AssignmentTask inside BooStudy OS workspace."""
    if submission_id and assignment_task_id:
        return (
            f'/task-workspace/?context_type=submission_task'
            f'&context_id={int(submission_id)}'
            f'&assignment_task_id={int(assignment_task_id)}&review=1'
        )
    if submission_id:
        return f'/submissions/{int(submission_id)}/grade'
    return ''


def _to_utc_aware(dt: Any) -> datetime | None:
    if dt is None:
        return None
    if isinstance(dt, date) and not isinstance(dt, datetime):
        return datetime.combine(dt, time.min, tzinfo=timezone.utc)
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
    period: str | None,
    date_from: str | None,
    date_to: str | None,
    tz_name: str,
) -> tuple[str, datetime | None, datetime | None, str | None, str | None]:
    p = (period or '30d').strip().lower()
    if p not in VALID_PERIODS:
        p = '30d'

    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    now_local = utc_now().astimezone(tz)
    today = now_local.date()

    if p == 'all':
        return 'all', None, None, None, None

    if p == '7d':
        start_d, end_d = today - timedelta(days=6), today
    elif p == '30d':
        start_d, end_d = today - timedelta(days=29), today
    elif p == 'month':
        start_d, end_d = today.replace(day=1), today
    elif p == 'year':
        yr = today.year if today.month >= 9 else today.year - 1
        start_d, end_d = date(yr, 9, 1), today
    else:
        try:
            start_d = date.fromisoformat((date_from or '').strip())
        except Exception:
            start_d = today - timedelta(days=29)
        try:
            end_d = date.fromisoformat((date_to or '').strip())
        except Exception:
            end_d = today
        if start_d > end_d:
            start_d, end_d = end_d, start_d

    start_utc = datetime.combine(start_d, time.min, tzinfo=tz).astimezone(timezone.utc)
    end_utc = datetime.combine(end_d, time.max, tzinfo=tz).astimezone(timezone.utc)
    return p, start_utc, end_utc, start_d.isoformat(), end_d.isoformat()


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


def _is_cancelled_status(raw_status: str | None) -> bool:
    st = (raw_status or '').strip().lower()
    return 'cancel' in st


def _is_missed_status(raw_status: str | None) -> bool:
    st = (raw_status or '').strip().lower()
    return st in ('missed', 'no_show', 'skipped', 'absent')


def _format_classwork_review_label(total: int, task_numbers: list[int]) -> str:
    """Honest joint lesson review label (never fake 'ждёт проверки' / 'не начато')."""
    if total <= 0:
        return '—'
    noun = 'задача' if (total % 10 == 1 and total % 100 != 11) else (
        'задачи' if (total % 10 in (2, 3, 4) and total % 100 not in (12, 13, 14)) else 'задач'
    )
    unique_nums = sorted({int(n) for n in task_numbers if n and int(n) > 0})
    if unique_nums:
        nums_str = ', '.join(f'№{n}' for n in unique_nums[:5])
        if len(unique_nums) > 5:
            nums_str += f' +{len(unique_nums) - 5}'
        return f'Разобрано: {total} {noun} ({nums_str})'
    return f'Разобрано: {total} {noun}'


def _plural_tasks(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return 'задача'
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return 'задачи'
    return 'задач'


def _plural_lessons(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return 'уроке'
    return 'уроках'


def _sanitize_review_summaries(summaries: Any) -> str:
    """Extract ONLY safe human-readable text from review_summaries, ignoring all '_' & internal keys."""
    if not summaries or not isinstance(summaries, dict):
        return ''
    parts = []
    for k, v in summaries.items():
        ks = str(k or '').strip()
        if not ks or ks.startswith('_') or ks.lower() in INTERNAL_REVIEW_SUMMARY_KEYS:
            continue
        if not v:
            continue
        label = WORK_TYPE_LABELS.get(ks.lower(), ks)
        if isinstance(v, dict):
            # Ignore internal workspace blobs that happen not to start with '_'
            if any(bad in v for bad in ('page_workspaces', 'workspace_files', 'code_snapshot', 'agenda')):
                continue
            comment = str(v.get('comment') or v.get('summary') or '').strip()
            status = str(v.get('status') or '').strip()
            pct = v.get('percent') if v.get('percent') is not None else v.get('score_percent')
            seg = ''
            if pct is not None:
                seg = f'{label}: {pct}%'
            elif comment:
                seg = f'{label}: {comment[:140]}'
            elif status and status.lower() not in ('pending', 'none', 'empty'):
                seg = f'{label}: {status}'
            if seg:
                parts.append(seg)
        elif isinstance(v, str) and v.strip():
            txt = v.strip()
            if not txt.startswith('{') and not txt.startswith('['):
                parts.append(f'{label}: {txt[:140]}')
    return ' · '.join(parts)


def _strip_outcome_block_from_notes(notes_text: str) -> str:
    """Remove duplicate 'Итог индивидуального урока: ...' block from Lesson.notes for clean display."""
    if not notes_text:
        return ''
    # Remove any repeated structured outcome blocks appended by lesson_studio_finish
    cleaned = re.sub(
        r'(?:^|\n{1,2})Итог индивидуального урока:.*?(?=(?:\n{2,}|\Z))',
        '',
        notes_text,
        flags=re.DOTALL,
    )
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned).strip()
    return cleaned


def _parse_outcome_lines_from_notes(notes_text: str) -> tuple[list[str], list[str], str]:
    """Parse completed/repeat/homework from legacy Lesson.notes summary block if _studio.outcome is absent."""
    if not notes_text or _STUDIO_OUTCOME_PREFIX not in notes_text:
        return [], [], ''
    idx = notes_text.rfind(_STUDIO_OUTCOME_PREFIX)
    block = notes_text[idx:].splitlines()
    completed: list[str] = []
    repeat: list[str] = []
    hw_parts: list[str] = []
    for ln in block[1:]:
        s = ln.strip()
        if not s:
            break
        if s.lower().startswith('освоено:'):
            val = s.split(':', 1)[1].strip()
            completed = [x.strip() for x in re.split(r'[;,]', val) if x.strip()]
        elif s.lower().startswith('повторить:'):
            val = s.split(':', 1)[1].strip()
            repeat = [x.strip() for x in re.split(r'[;,]', val) if x.strip()]
        elif s.lower().startswith('домашнее задание:'):
            hw_parts.append(s.split(':', 1)[1].strip())
        elif hw_parts:
            hw_parts.append(s)
    return completed, repeat, '\n'.join(hw_parts).strip()


def _extract_unified_lesson_outcome(lesson: Lesson, outcome_obj: LessonOutcome | None) -> dict[str, Any]:
    """Delegate to canonical outcome_service so analytics & lesson room always match 1-to-1."""
    from app.lessons.outcome_service import read_unified_lesson_outcome
    data = read_unified_lesson_outcome(lesson, outcome_obj)
    summaries = lesson.review_summaries if isinstance(lesson.review_summaries, dict) else {}
    data['review_summary_text'] = _sanitize_review_summaries(summaries)
    return data


def _trainer_source_label(raw_mode: str | None) -> str:
    m = (raw_mode or '').strip().lower()
    mapping = {
        'trainer': 'Тренажёр',
        'smart_trainer': 'Умный тренажёр',
        'practice': 'Тренажёр (практика)',
        'rematch': 'Реванш (ошибки)',
        'blitz': 'Блиц-тренажёр',
    }
    return mapping.get(m, 'Тренажёр')


def _short_course_label(title: str) -> str:
    t = (title or '').strip()
    if not t:
        return 'Общее'
    tl = t.lower()
    if 'информатик' in tl and 'егэ' in tl:
        return 'Информатика ЕГЭ'
    if 'информатик' in tl and 'огэ' in tl:
        return 'Информатика ОГЭ'
    if 'математик' in tl and 'профил' in tl:
        return 'Математика Профиль'
    if 'математик' in tl and 'баз' in tl:
        return 'Математика База'
    if 'математик' in tl and 'огэ' in tl:
        return 'Математика ОГЭ'
    if 'python' in tl:
        return 'Python'
    return t[:26]


def _resolve_course_meta(
    exam_courses_by_id: dict[int, Course],
    *,
    task_obj: Tasks | None = None,
    assignment_obj: Assignment | None = None,
    lesson_obj: Lesson | None = None,
) -> tuple[str, str]:
    """Return canonical (course_key, course_label) so Math №6 never merges with Informatics №6."""
    cid = None
    if task_obj is not None and getattr(task_obj, 'course_id', None):
        cid = int(task_obj.course_id)
    elif assignment_obj is not None and getattr(assignment_obj, 'exam_course_id', None):
        cid = int(assignment_obj.exam_course_id)
    elif lesson_obj is not None and getattr(lesson_obj, 'exam_course_id', None):
        cid = int(lesson_obj.exam_course_id)

    if cid is not None and cid in exam_courses_by_id:
        ec = exam_courses_by_id[cid]
        return f'ec:{cid}', _short_course_label(ec.title)
    if cid is not None:
        return f'ec:{cid}', f'Курс #{cid}'

    subj = (getattr(lesson_obj, 'subject', None) or '').strip() if lesson_obj is not None else ''
    if subj:
        return f'subj:{subj.lower()[:24]}', _short_course_label(subj)
    return 'general', 'Общее'


def _load_exam_courses_map() -> dict[int, Course]:
    try:
        return {int(ec.id): ec for ec in Course.query.all()}
    except Exception:
        return {}


def _get_family_comments_for_students(student_ids: list[int], tz_name: str, actor: User | None = None, is_admin: bool = False) -> list[dict[str, Any]]:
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
            can_edit = bool(is_admin or (actor is not None and r.author_id == actor.id))
            out.append({
                'id': r.id,
                'student_id': r.student_id,
                'body': r.body or '',
                'author_name': author_name,
                'author_role': getattr(author, 'role', '') if author else '',
                'lesson_id': r.lesson_id,
                'created_at': _format_local_dt(r.created_at, tz_name),
                'can_edit': can_edit,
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


def _resolve_selected_scope(
    actor: User,
    *,
    mode: str,
    group_id: int | None,
    student_ids_param: list[int] | None,
) -> tuple[str, int | None, list[int], list[Student], list[SchoolGroup], dict[int, list[int]], dict[int, Student], bool]:
    all_students, groups, group_members, admin = resolve_teacher_catalog(actor)
    students_by_id: dict[int, Student] = {int(s.student_id): s for s in all_students}
    allowed_id_set = set(students_by_id.keys())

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

    return norm_mode, selected_group_id, selected_ids, all_students, groups, group_members, students_by_id, admin


def _classify_matrix_status(
    total: int,
    correct: int,
    active_hw_count: int,
    pending_review_count: int,
    lesson_review_count: int,
) -> tuple[str, str]:
    """Canonical transparent status rules matching UI legend."""
    if total > 0:
        pct = round((correct / total) * 100, 1)
        if pct < 60:
            return 'gap', 'Пробел'
        if total >= 2 and pct >= 80:
            return 'strong', 'Сильно'
        return 'working', 'В работе'
    if active_hw_count > 0 or pending_review_count > 0:
        return 'assigned', 'Выдано в ДЗ'
    if lesson_review_count > 0:
        return 'lesson_only', 'Разбор на уроке'
    return 'working', 'В работе'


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
    course_key_filter: str | None = None,
) -> dict[str, Any]:
    tz_name = effective_timezone_name(actor)
    (
        norm_mode,
        selected_group_id,
        selected_ids,
        all_students,
        groups,
        group_members,
        students_by_id,
        admin,
    ) = _resolve_selected_scope(
        actor, mode=mode, group_id=group_id, student_ids_param=student_ids_param
    )

    avatar_pool = collect_existing_avatar_files()

    def _avatar_meta(st: Student) -> tuple[str, str]:
        raw = getattr(getattr(st, 'user', None), 'avatar_url', None)
        safe = resolve_safe_avatar_url(raw, existing_files=avatar_pool, fallback='')
        return safe, make_initials(st.name or (st.user.full_name if getattr(st, 'user', None) else None))

    is_single_student = len(selected_ids) == 1
    single_student = students_by_id.get(selected_ids[0]) if is_single_student else None

    period_key, start_utc, end_utc, date_from_str, date_to_str = _resolve_period_bounds(
        period, date_from, date_to, tz_name
    )

    wt_filter_raw = (work_type_filter or 'all').strip().lower()
    wt_filter = wt_filter_raw if wt_filter_raw in WORK_TYPES else 'all'
    ck_filter = (course_key_filter or 'all').strip() or 'all'

    exam_courses_by_id = _load_exam_courses_map()

    student_group_names: dict[int, list[str]] = defaultdict(list)
    for g in groups:
        for sid in group_members.get(int(g.group_id), []):
            student_group_names[sid].append(g.title)

    selected_user_ids = [
        int(students_by_id[sid].user_id)
        for sid in selected_ids
        if sid in students_by_id and students_by_id[sid].user_id is not None
    ]
    profiles_by_uid: dict[int, UserProfile] = {}
    if selected_user_ids:
        for prof in UserProfile.query.filter(UserProfile.user_id.in_(selected_user_ids)).all():
            profiles_by_uid[int(prof.user_id)] = prof

    # ---- Lessons (all_lessons_rows also gives honest all-time cancelled hint!) ----
    all_lessons_rows: list[Lesson] = []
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

    all_time_cancelled_count = sum(1 for l in all_lessons_rows if _is_cancelled_status(l.status))
    all_time_missed_count = sum(1 for l in all_lessons_rows if _is_missed_status(l.status))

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
            .options(joinedload(LessonTask.task), joinedload(LessonTask.lesson))
            .filter(LessonTask.lesson_id.in_(lesson_ids))
            .all()
        )
        for lt in lesson_tasks:
            lesson_tasks_by_lesson[int(lt.lesson_id)].append(lt)

    family_comments = _get_family_comments_for_students(selected_ids, tz_name, actor=actor, is_admin=admin)
    family_comments_by_lesson: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for fc in family_comments:
        if fc.get('lesson_id'):
            family_comments_by_lesson[int(fc['lesson_id'])].append(fc)

    now_utc = utc_now()
    lessons_completed = lessons_planned = lessons_cancelled = lessons_missed = lessons_in_progress = 0
    rescheduled_lessons_count = reschedule_events_total = 0

    for l in lessons:
        st = (l.status or 'planned').strip().lower()
        if st == 'completed':
            lessons_completed += 1
        elif _is_cancelled_status(st):
            lessons_cancelled += 1
        elif _is_missed_status(st):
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

    # ---- Submissions (SINGLE SOURCE OF TRUTH!) ----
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

    # Active/open assignment tasks so unsubmitted numbers (e.g. №11) APPEAR in matrix!
    open_sub_ids = [
        int(s.submission_id) for s in all_student_submissions_for_overdue
        if (s.status or '').upper() in OPEN_SUBMISSION_STATUSES
    ]
    open_sub_by_id = {
        int(s.submission_id): s for s in all_student_submissions_for_overdue
        if (s.status or '').upper() in OPEN_SUBMISSION_STATUSES
    }
    open_asg_ids = list({int(s.assignment_id) for s in open_sub_by_id.values() if s.assignment_id})
    asg_tasks_by_asg_id: dict[int, list[AssignmentTask]] = defaultdict(list)
    if open_asg_ids:
        for at in (
            AssignmentTask.query
            .options(joinedload(AssignmentTask.task), joinedload(AssignmentTask.assignment))
            .filter(AssignmentTask.assignment_id.in_(open_asg_ids))
            .all()
        ):
            asg_tasks_by_asg_id[int(at.assignment_id)].append(at)

    # Index already-graded answer (submission_id, assignment_task_id) so we don't double-count as open
    graded_answer_keys: set[tuple[int, int]] = {
        (int(a.submission_id), int(a.assignment_task_id))
        for a in answers
        if a.is_correct is not None and a.submission_id and a.assignment_task_id
    }

    # Genuine unlinked trainer AnalyticsEvents ONLY (never homework/manual/grade duplicates)
    events: list[AnalyticsEvent] = []
    if selected_user_ids:
        ev_q = AnalyticsEvent.query.filter(
            AnalyticsEvent.user_id.in_(selected_user_ids),
            AnalyticsEvent.submission_id.is_(None),
            AnalyticsEvent.answer_id.is_(None),
            func.lower(func.coalesce(AnalyticsEvent.mode, '')).in_(sorted(GENUINE_TRAINER_MODES)),
        )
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

    # ---- 4 Work Types Summary (HONEST classwork = joint lesson review coverage!) ----
    type_buckets: dict[str, dict[str, Any]] = {
        wt: {
            'key': wt,
            'label': WORK_TYPE_LABELS[wt],
            'label_long': WORK_TYPE_LABELS_LONG[wt],
            'count_total': 0,
            'count_graded': 0,
            'count_done': 0,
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

    cw_lt_total = 0
    cw_lesson_ids_set: set[int] = set()
    for lt in lesson_tasks:
        lt_type = _normalize_work_type(lt.assignment_type or 'homework')
        if lt_type != 'classwork':
            continue
        cw_lt_total += 1
        cw_lesson_ids_set.add(int(lt.lesson_id))

    work_types_summary = []
    for wt in WORK_TYPES:
        b = type_buckets[wt]
        if wt == 'classwork':
            # Classwork = joint teacher+student review, NOT an independent % score!
            lc = len(cw_lesson_ids_set)
            if cw_lt_total > 0:
                work_types_summary.append({
                    'key': wt,
                    'label': b['label'],
                    'label_long': b['label_long'],
                    'count_total': cw_lt_total,
                    'count_graded': 0,
                    'count_done': cw_lt_total,
                    'lessons_with_cw': lc,
                    'avg_pct': None,
                    'display_value': f'{cw_lt_total} {_plural_tasks(cw_lt_total)}',
                    'has_data': True,
                    'metric_mode': 'coverage',
                    'subtext': f'на {lc} {_plural_lessons(lc)} · совместный разбор',
                    'formula': 'Классные задания разбираются вместе с преподавателем на уроке и не влияют на % самостоятельных работ.',
                })
            elif b['count_total'] > 0:
                vals = b['pct_values']
                avg_v = round(sum(vals) / len(vals), 1) if vals else 0.0
                work_types_summary.append({
                    'key': wt,
                    'label': b['label'],
                    'label_long': b['label_long'],
                    'count_total': b['count_total'],
                    'count_graded': b['count_graded'],
                    'count_done': b['count_done'],
                    'lessons_with_cw': 0,
                    'avg_pct': avg_v,
                    'display_value': f'{avg_v}%' if vals else '—',
                    'has_data': len(vals) > 0,
                    'metric_mode': 'accuracy',
                    'subtext': f'Проверено: {b["count_graded"]} из {b["count_total"]}',
                    'formula': 'Классные работы, выданные как отдельные Assignments.',
                })
            else:
                work_types_summary.append({
                    'key': wt,
                    'label': b['label'],
                    'label_long': b['label_long'],
                    'count_total': 0,
                    'count_graded': 0,
                    'count_done': 0,
                    'lessons_with_cw': 0,
                    'avg_pct': None,
                    'display_value': '—',
                    'has_data': False,
                    'metric_mode': 'coverage',
                    'subtext': 'На уроках не разбиралось',
                    'formula': 'Классные задания разбираются вместе с преподавателем на уроке и не влияют на % самостоятельных работ.',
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
                'display_value': f'{avg_v}%' if has_data else '—',
                'has_data': has_data,
                'metric_mode': 'accuracy',
                'subtext': subtext,
                'formula': f'Средний % по проверенным работам типа «{b["label_long"]}» (без архивных и отозванных).',
            })

    # Overall average score (strictly independent graded submissions)
    graded_subs = [s for s in submissions if s.status == 'GRADED' and s.percentage is not None]
    submitted_subs = [s for s in submissions if s.status in {'GRADED', 'SUBMITTED', 'NEEDS_MANUAL_REVIEW'}]
    avg_score = round(sum(float(s.percentage) for s in graded_subs) / len(graded_subs), 1) if graded_subs else 0.0

    # Homework on-time %
    hw_submitted = [
        s for s in submitted_subs
        if _normalize_work_type(getattr(s.assignment, 'assignment_type', None)) == 'homework'
    ]
    basis_for_ontime = hw_submitted if hw_submitted else submitted_subs
    on_time_cnt = sum(1 for s in basis_for_ontime if not getattr(s, 'is_late', False))
    late_cnt = len(basis_for_ontime) - on_time_cnt
    hw_on_time_pct = round((on_time_cnt / len(basis_for_ontime)) * 100, 1) if basis_for_ontime else 0.0

    # Current overdue right now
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

    # ---- Subject-split Task Number Matrix: key = (course_key, task_number) ----
    # Independent accuracy counts: Answers (hw/test/exam/classwork-assignment) + non-classwork LessonTasks
    # + genuine unlinked trainer AnalyticsEvents (NEVER homework_manual/homework_teacher_grade).
    # Joint LessonTasks(classwork) ONLY increment lesson_review_count!
    # Open/active AssignmentTasks increment active_hw_count / pending_review_count!
    matrix_map: dict[tuple[str, int], dict[str, Any]] = {}
    available_courses: dict[str, str] = {}

    def _get_entry(ckey: str, clabel: str, num: int) -> dict[str, Any]:
        available_courses[ckey] = clabel
        k = (ckey, num)
        entry = matrix_map.get(k)
        if entry is None:
            entry = {
                'course_key': ckey,
                'course_label': clabel,
                'task_number': num,
                'total': 0,
                'correct': 0,
                'by_type': {wt: {'total': 0, 'correct': 0} for wt in ('homework', 'test', 'exam')},
                'trainer_count': 0,
                'trainer_correct': 0,
                'lesson_review_count': 0,
                'active_hw_count': 0,
                'pending_review_count': 0,
                'last_seen': None,
            }
            matrix_map[k] = entry
        return entry

    def _touch_independent(ckey: str, clabel: str, num: int, is_correct: bool, wt: str | None, ts: Any, *, is_trainer: bool = False) -> None:
        if num < 0 or num > 100:
            return
        entry = _get_entry(ckey, clabel, num)
        entry['total'] += 1
        if is_correct:
            entry['correct'] += 1
        if wt in entry['by_type']:
            entry['by_type'][wt]['total'] += 1
            if is_correct:
                entry['by_type'][wt]['correct'] += 1
        elif is_trainer:
            entry['trainer_count'] += 1
            if is_correct:
                entry['trainer_correct'] += 1
        aware_ts = _to_utc_aware(ts)
        if aware_ts and (entry['last_seen'] is None or aware_ts > entry['last_seen']):
            entry['last_seen'] = aware_ts

    # 1. Graded Answers (independent submissions)
    for ans in answers:
        if ans.is_correct is None:
            continue
        at = ans.assignment_task
        task_obj = at.task if at else None
        if task_obj is None:
            continue
        num = int(getattr(task_obj, 'task_number', 0) or 0)
        if num < 0 or num > 100:
            continue
        sub = ans.submission
        asg_obj = getattr(sub, 'assignment', None)
        wt = _normalize_work_type(getattr(asg_obj, 'assignment_type', None))
        if wt_filter != 'all' and wt != wt_filter:
            continue
        ckey, clabel = _resolve_course_meta(exam_courses_by_id, task_obj=task_obj, assignment_obj=asg_obj)
        _touch_independent(ckey, clabel, num, bool(ans.is_correct), wt, ans.reviewed_at or ans.updated_at or ans.created_at)

    # 2. LessonTasks: classwork -> lesson_review_count ONLY; homework/test/exam graded -> independent
    for lt in lesson_tasks:
        task_obj = lt.task
        if task_obj is None:
            continue
        num = int(getattr(task_obj, 'task_number', 0) or 0)
        if num < 0 or num > 100:
            continue
        lt_wt = _normalize_work_type(lt.assignment_type or 'homework')
        if wt_filter != 'all' and lt_wt != wt_filter:
            continue
        ckey, clabel = _resolve_course_meta(exam_courses_by_id, task_obj=task_obj, lesson_obj=lt.lesson)
        if lt_wt == 'classwork':
            entry = _get_entry(ckey, clabel, num)
            entry['lesson_review_count'] += 1
            aware_ts = _to_utc_aware(lt.date_assigned)
            if aware_ts and (entry['last_seen'] is None or aware_ts > entry['last_seen']):
                entry['last_seen'] = aware_ts
        else:
            st = (lt.status or '').strip().lower()
            is_checked = (lt.submission_correct is not None) or (st == 'graded')
            if is_checked:
                _touch_independent(ckey, clabel, num, bool(lt.submission_correct is True), lt_wt, lt.date_assigned)

    # 3. Active / unsubmitted / pending-review AssignmentTasks (so №11 and Авторское appear in matrix!)
    for sub_id, sub in open_sub_by_id.items():
        asg_obj = getattr(sub, 'assignment', None)
        wt = _normalize_work_type(getattr(asg_obj, 'assignment_type', None))
        if wt_filter != 'all' and wt != wt_filter:
            continue
        sub_st = (sub.status or '').upper()
        for at in asg_tasks_by_asg_id.get(int(sub.assignment_id), []):
            if (sub_id, int(at.assignment_task_id)) in graded_answer_keys:
                continue
            task_obj = at.task
            if task_obj is None:
                continue
            num = int(getattr(task_obj, 'task_number', 0) or 0)
            if num < 0 or num > 100:
                continue
            ckey, clabel = _resolve_course_meta(exam_courses_by_id, task_obj=task_obj, assignment_obj=asg_obj)
            entry = _get_entry(ckey, clabel, num)
            if sub_st in ('SUBMITTED', 'NEEDS_MANUAL_REVIEW'):
                entry['pending_review_count'] += 1
            else:
                entry['active_hw_count'] += 1

    # 4. Genuine unlinked trainer AnalyticsEvents ONLY (prefer Tasks.task_number over ev.task_type)
    if wt_filter == 'all' and events:
        task_ids_from_ev = list({int(ev.task_id) for ev in events if ev.task_id})
        ev_tasks_by_id: dict[int, Tasks] = {}
        if task_ids_from_ev:
            for t in Tasks.query.filter(Tasks.task_id.in_(task_ids_from_ev)).all():
                ev_tasks_by_id[int(t.task_id)] = t
        for ev in events:
            if not _is_genuine_trainer_event(ev):
                continue
            t_obj = ev_tasks_by_id.get(int(ev.task_id)) if ev.task_id else None
            if t_obj is not None:
                tnum = int(getattr(t_obj, 'task_number', 0) or 0)
            else:
                tnum = int(ev.task_type) if ev.task_type is not None else -1
            if tnum < 0 or tnum > 100:
                continue
            ckey, clabel = _resolve_course_meta(exam_courses_by_id, task_obj=t_obj)
            _touch_independent(ckey, clabel, tnum, bool(ev.is_correct), None, ev.timestamp, is_trainer=True)

    # Sort courses cleanly & build matrix list (task_number == 0 "Авторское" sorts LAST within its course!)
    exam_courses_list = [
        {'key': k, 'label': v}
        for k, v in sorted(available_courses.items(), key=lambda kv: (kv[0] == 'general', kv[1]))
    ]
    if ck_filter != 'all' and ck_filter not in available_courses:
        ck_filter = 'all'

    task_matrix = []
    problem_topics = []
    strong_topics = []
    for (ckey, num) in sorted(
        matrix_map.keys(),
        key=lambda x: (x[0] == 'general', available_courses.get(x[0], ''), x[1] == 0, x[1]),
    ):
        if ck_filter != 'all' and ckey != ck_filter:
            continue
        e = matrix_map[(ckey, num)]
        total, correct = e['total'], e['correct']
        pct = round((correct / total) * 100, 1) if total > 0 else None
        status_key, status_label = _classify_matrix_status(
            total, correct, e['active_hw_count'], e['pending_review_count'], e['lesson_review_count']
        )

        by_type_fmt = {}
        for wt in ('homework', 'test', 'exam'):
            bt = e['by_type'][wt]
            by_type_fmt[wt] = {
                'total': bt['total'],
                'correct': bt['correct'],
                'pct': round((bt['correct'] / bt['total']) * 100) if bt['total'] > 0 else None,
            }

        is_author = (num == 0)
        row_item = {
            'course_key': ckey,
            'course_label': e['course_label'],
            'task_number': num,
            'is_author': is_author,
            'label': 'Авторское' if is_author else f'№{num}',
            'sublabel': 'Без номера ЕГЭ' if is_author else '',
            'total': total,
            'correct': correct,
            'pct': pct,
            'status': status_key,
            'status_label': status_label,
            'by_type': by_type_fmt,
            'trainer_count': e['trainer_count'],
            'trainer_correct': e['trainer_correct'],
            'trainer_pct': round((e['trainer_correct'] / e['trainer_count']) * 100) if e['trainer_count'] > 0 else None,
            'lesson_review_count': e['lesson_review_count'],
            'active_hw_count': e['active_hw_count'],
            'pending_review_count': e['pending_review_count'],
            'last_seen': _format_local_date(e['last_seen'], tz_name) if e['last_seen'] else '—',
            'rematch_due': rematch_due_by_num.get(num, 0),
        }
        task_matrix.append(row_item)
        if status_key == 'gap':
            problem_topics.append(row_item)
        elif status_key == 'strong':
            strong_topics.append(row_item)

    problem_topics.sort(key=lambda r: (r['pct'] if r['pct'] is not None else 999, -r['total']))
    strong_topics.sort(key=lambda r: (-(r['pct'] or 0), -r['total']))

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

    # ---- Dynamics Timeline ----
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

    # ---- Per-Student Summary Table ----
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

    # ---- Full Lesson History (CLEAN unified outcome, ZERO _os_* garbage, ZERO duplicates!) ----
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
        cw_nums = []
        for lt in l_tasks:
            lt_type = _normalize_work_type(lt.assignment_type or 'homework')
            if lt_type != 'classwork':
                continue
            t_obj = lt.task
            tnum = int(t_obj.task_number) if t_obj and t_obj.task_number else None
            if tnum:
                cw_nums.append(tnum)
            cw_items.append({
                'lesson_task_id': lt.lesson_task_id,
                'task_id': lt.task_id,
                'task_number': tnum,
                'teacher_comment': (lt.teacher_comment or '').strip(),
            })
        cw_label = _format_classwork_review_label(len(cw_items), cw_nums)

        out_obj = outcomes_by_lesson.get(int(l.lesson_id))
        uo = _extract_unified_lesson_outcome(l, out_obj)
        lesson_fc = family_comments_by_lesson.get(int(l.lesson_id), [])

        has_outcome = bool(
            uo['completed'] or uo['repeat'] or uo['next_action'] or uo['mastery'] or uo['comprehension_score']
            or uo['private_note'] or uo['lesson_notes'] or uo['homework_result_notes'] or uo['review_summary_text']
            or (uo['published'] and uo['homework'])
        )

        # Clean 1-line deduplicated preview
        preview_parts = []
        if uo['completed']:
            preview_parts.append('Освоено: ' + ', '.join(uo['completed'][:3]))
        if uo['repeat']:
            preview_parts.append('Повторить: ' + ', '.join(uo['repeat'][:2]))
        if not preview_parts:
            if uo['lesson_notes']:
                preview_parts.append(uo['lesson_notes'][:160])
            elif uo['private_note']:
                preview_parts.append(uo['private_note'][:160])
            elif uo['homework_result_notes']:
                preview_parts.append('ДЗ: ' + uo['homework_result_notes'][:120])
            elif uo['review_summary_text']:
                preview_parts.append(uo['review_summary_text'][:120])
            elif uo['homework_result_percent'] is not None:
                preview_parts.append(f"ДЗ на уроке: {uo['homework_result_percent']}%")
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
            'classwork_total': len(cw_items),
            'classwork_label': cw_label,
            'classwork_items': cw_items,
            'has_outcome': has_outcome,
            'outcome_preview': outcome_preview,
            'room_url': f'/lesson/{l.lesson_id}/room',
            'outcome_detail': {
                **uo,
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
                'completed_text': uo['completed_text'],
                'repeat_text': uo['repeat_text'],
                'homework': uo['homework'],
                'next_action': uo['next_action'],
                'mastery_label': uo['mastery_label'],
                'comprehension_score': uo['comprehension_score'],
                'private_note': uo['private_note'],
                'lesson_notes': uo['lesson_notes'],
                'hw_result_notes': uo['homework_result_notes'],
                'review_summary_text': uo['review_summary_text'],
            })

    # ---- 360° Dossier: Note Items (multi-note CRUD) + legacy TeacherStudentNote + historical Student.notes ----
    private_notes = []
    if selected_ids:
        try:
            niq = (
                TeacherStudentNoteItem.query
                .options(joinedload(TeacherStudentNoteItem.student))
                .filter(
                    TeacherStudentNoteItem.student_id.in_(selected_ids),
                    TeacherStudentNoteItem.deleted_at.is_(None),
                )
            )
            if not admin:
                niq = niq.filter(TeacherStudentNoteItem.teacher_id == actor.id)
            for ni in niq.order_by(TeacherStudentNoteItem.created_at.desc(), TeacherStudentNoteItem.id.desc()).limit(150).all():
                if (ni.body or '').strip():
                    private_notes.append({
                        'id': f'item-{ni.id}',
                        'raw_id': ni.id,
                        'source': 'note_item',
                        'source_label': 'Личная заметка',
                        'student_id': ni.student_id,
                        'student_name': ni.student.name if ni.student else f'Ученик #{ni.student_id}',
                        'body': ni.body.strip(),
                        'created_at': _format_local_dt(ni.created_at, tz_name),
                        'updated_at': _format_local_dt(ni.updated_at, tz_name),
                        'can_edit': bool(admin or ni.teacher_id == actor.id),
                    })
        except Exception as exc:
            logger.warning('Failed to load TeacherStudentNoteItem: %s', exc)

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
                        'id': f'pair-{n.id}',
                        'raw_id': n.id,
                        'source': 'teacher_note',
                        'source_label': 'Рабочая заметка',
                        'student_id': n.student_id,
                        'student_name': n.student.name if n.student else f'Ученик #{n.student_id}',
                        'body': n.notes.strip(),
                        'created_at': _format_local_dt(n.updated_at, tz_name),
                        'updated_at': _format_local_dt(n.updated_at, tz_name),
                        'can_edit': bool(admin or n.teacher_id == actor.id),
                    })
        except Exception as exc:
            logger.warning('Failed to load TeacherStudentNote: %s', exc)

        for sid in selected_ids:
            st = students_by_id.get(sid)
            if st and (st.notes or '').strip():
                private_notes.append({
                    'id': f'legacy-{sid}',
                    'raw_id': sid,
                    'source': 'student_notes',
                    'source_label': 'Заметка из карточки ученика',
                    'student_id': sid,
                    'student_name': st.name or f'Ученик #{sid}',
                    'body': st.notes.strip(),
                    'created_at': _format_local_dt(st.updated_at, tz_name),
                    'updated_at': _format_local_dt(st.updated_at, tz_name),
                    'can_edit': True,
                })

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

    # Works registry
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

    period_short = PERIOD_LABELS_SHORT.get(period_key, period_key)
    problem_labels_str = ', '.join(
        (f"{t['label']} ({t['course_label']})" if len(exam_courses_list) > 1 else t['label'])
        for t in problem_topics[:6]
    ) if problem_topics else 'нет'
    kpi_explanations = {
        'attendance': {
            'formula': 'Проведено / (Проведено + Отменено + Пропуски) × 100%',
            'breakdown': f'За период ({period_short}): проведено {lessons_completed} из {finished_total} · отменено {lessons_cancelled + lessons_missed} · перенесено {rescheduled_lessons_count}',
        },
        'avg_score': {
            'formula': 'Среднее значение % по проверенным самостоятельным работам (GRADED) за выбранный период. Совместный разбор на уроке не влияет на этот показатель.',
            'breakdown': f'Проверено: {len(graded_subs)} из {len(submissions)} работ в выборке',
        },
        'hw_on_time': {
            'formula': 'Сдано до дедлайна / Все сданные ДЗ за период × 100%. Текущие просрочки считаются отдельно по открытым работам.',
            'breakdown': f'{on_time_cnt} из {len(basis_for_ontime)} до дедлайна · с опозданием: {late_cnt} · сейчас просрочено: {current_overdue_total}',
        },
        'problem_topics': {
            'formula': 'Номера экзамена (с разделением по предметам) с успехом < 60% по самостоятельным работам. Совместный разбор на уроках не учитывается.',
            'breakdown': f'Пробелы: {problem_labels_str}',
        },
    }

    return {
        'mode': norm_mode,
        'selected_group_id': selected_group_id,
        'selected_student_ids': selected_ids,
        'is_single_student': is_single_student,
        'single_student': single_student_payload,
        'period': period_key,
        'period_short': period_short,
        'date_from': date_from_str,
        'date_to': date_to_str,
        'work_type': wt_filter,
        'course_key': ck_filter,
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
            'all_time_cancelled_count': all_time_cancelled_count,
            'all_time_missed_count': all_time_missed_count,
            'debtors_count': len(debtors),
            'classwork_total': cw_lt_total,
            'classwork_lessons_count': len(cw_lesson_ids_set),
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
            'exam_courses': exam_courses_list,
            'assignments': available_assignments,
        },
    }


def build_matrix_detail(
    actor: User,
    *,
    mode: str = 'all',
    group_id: int | None = None,
    student_ids_param: list[int] | None = None,
    period: str = '30d',
    date_from: str | None = None,
    date_to: str | None = None,
    work_type_filter: str | None = None,
    course_key: str = 'all',
    task_number: int,
) -> dict[str, Any]:
    """Full transparent Drill-Down for one (course_key, task_number) row in the Task Matrix."""
    tz_name = effective_timezone_name(actor)
    (
        _norm_mode,
        _selected_group_id,
        selected_ids,
        _all_students,
        _groups,
        _group_members,
        students_by_id,
        admin,
    ) = _resolve_selected_scope(
        actor, mode=mode, group_id=group_id, student_ids_param=student_ids_param
    )

    period_key, start_utc, end_utc, _, _ = _resolve_period_bounds(period, date_from, date_to, tz_name)
    wt_filter_raw = (work_type_filter or 'all').strip().lower()
    wt_filter = wt_filter_raw if wt_filter_raw in WORK_TYPES else 'all'
    ck = (course_key or 'all').strip() or 'all'
    tnum = int(task_number)
    exam_courses_by_id = _load_exam_courses_map()

    course_label = 'Все предметы'
    if ck.startswith('ec:') and ck[3:].isdigit():
        ec_obj = exam_courses_by_id.get(int(ck[3:]))
        if ec_obj:
            course_label = _short_course_label(ec_obj.title)
    elif ck.startswith('subj:'):
        course_label = ck[5:].title()
    elif ck in ('general', 'none'):
        ck = 'general'
        course_label = 'Общее'

    selected_user_ids = [
        int(students_by_id[sid].user_id)
        for sid in selected_ids
        if sid in students_by_id and students_by_id[sid].user_id is not None
    ]

    independent_items: list[dict[str, Any]] = []
    active_items: list[dict[str, Any]] = []
    lesson_reviews: list[dict[str, Any]] = []
    event_items: list[dict[str, Any]] = []

    if not selected_ids:
        return {
            'course_key': ck, 'course_label': course_label, 'task_number': tnum,
            'is_author': tnum == 0,
            'label': 'Авторское' if tnum == 0 else f'№{tnum}',
            'summary': {'indep_correct': 0, 'indep_total': 0, 'indep_pct': None, 'lesson_reviews_count': 0, 'active_count': 0, 'trainer_count': 0},
            'independent': [], 'active_assignments': [], 'lesson_reviews': [], 'trainer_events': [],
        }

    task_num_filter = or_(Tasks.task_number == 0, Tasks.task_number.is_(None)) if tnum == 0 else (Tasks.task_number == tnum)

    def _manual_meta(t_obj: Tasks | None) -> dict[str, Any]:
        is_man = bool(t_obj is not None and str(getattr(t_obj, 'site_task_id', None) or '').startswith('manual:'))
        can_edit = bool(is_man and (admin or getattr(t_obj, 'created_by_id', None) == actor.id))
        return {
            'is_manual': is_man,
            'can_edit_number': can_edit,
            'task_number': int(getattr(t_obj, 'task_number', 0) or 0) if t_obj is not None else tnum,
        }

    # 1. Submissions in scope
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

    filtered_sub_ids = []
    open_subs_by_id = {}
    for s in all_subs:
        atype = _normalize_work_type(getattr(s.assignment, 'assignment_type', None))
        if wt_filter != 'all' and atype != wt_filter:
            continue
        ts = s.graded_at or s.submitted_at or s.updated_at or s.created_at
        if _in_range(ts, start_utc, end_utc):
            filtered_sub_ids.append(int(s.submission_id))
        if (s.status or '').upper() in OPEN_SUBMISSION_STATUSES:
            open_subs_by_id[int(s.submission_id)] = s

    graded_answer_keys: set[tuple[int, int]] = set()

    if filtered_sub_ids:
        ans_rows = (
            Answer.query
            .join(AssignmentTask, AssignmentTask.assignment_task_id == Answer.assignment_task_id)
            .join(Tasks, Tasks.task_id == AssignmentTask.task_id)
            .options(
                joinedload(Answer.assignment_task).joinedload(AssignmentTask.task),
                joinedload(Answer.submission).joinedload(Submission.assignment),
                joinedload(Answer.submission).joinedload(Submission.student),
            )
            .filter(Answer.submission_id.in_(filtered_sub_ids), task_num_filter)
            .all()
        )
        for ans in ans_rows:
            if ans.is_correct is None:
                continue
            at = ans.assignment_task
            t_obj = at.task if at else None
            sub = ans.submission
            asg = getattr(sub, 'assignment', None)
            row_ck, row_cl = _resolve_course_meta(exam_courses_by_id, task_obj=t_obj, assignment_obj=asg)
            if ck != 'all' and row_ck != ck:
                continue
            if ck == 'all' and course_label == 'Все предметы':
                course_label = row_cl
            wt = _normalize_work_type(getattr(asg, 'assignment_type', None)) or 'homework'
            graded_answer_keys.add((int(ans.submission_id), int(ans.assignment_task_id)))
            ts = ans.reviewed_at or ans.updated_at or ans.created_at
            independent_items.append({
                'date_label': _format_local_dt(ts, tz_name),
                'sort_ts': (_to_utc_aware(ts) or datetime.min.replace(tzinfo=timezone.utc)).isoformat(),
                'title': asg.title if asg else f'Работа #{sub.assignment_id}',
                'student_name': sub.student.name if sub and sub.student else '',
                'work_type': wt,
                'work_type_label': WORK_TYPE_LABELS_LONG.get(wt, wt),
                'course_label': row_cl,
                'task_id': t_obj.task_id if t_obj else None,
                'assignment_task_id': int(ans.assignment_task_id) if ans.assignment_task_id else None,
                'task_topic': _task_topic_hint(t_obj),
                **_manual_meta(t_obj),
                'is_correct': bool(ans.is_correct),
                'status_label': 'Верно' if ans.is_correct else 'Ошибка',
                'score': ans.score,
                'max_score': getattr(at, 'max_score', None),
                'student_answer': (ans.value or '').strip()[:120],
                'correct_answer': (getattr(t_obj, 'answer', None) or '').strip()[:120],
                'link_url': _submission_task_review_url(ans.submission_id, ans.assignment_task_id),
            })

    # Active/open assignments containing task_number
    open_asg_ids = list({int(s.assignment_id) for s in open_subs_by_id.values() if s.assignment_id})
    if open_asg_ids:
        at_rows = (
            AssignmentTask.query
            .join(Tasks, Tasks.task_id == AssignmentTask.task_id)
            .options(joinedload(AssignmentTask.task), joinedload(AssignmentTask.assignment))
            .filter(AssignmentTask.assignment_id.in_(open_asg_ids), task_num_filter)
            .all()
        )
        at_by_asg: dict[int, list[AssignmentTask]] = defaultdict(list)
        for at in at_rows:
            at_by_asg[int(at.assignment_id)].append(at)
        for sub_id, sub in open_subs_by_id.items():
            asg = getattr(sub, 'assignment', None)
            wt = _normalize_work_type(getattr(asg, 'assignment_type', None)) or 'homework'
            st_up = (sub.status or '').upper()
            for at in at_by_asg.get(int(sub.assignment_id), []):
                if (sub_id, int(at.assignment_task_id)) in graded_answer_keys:
                    continue
                t_obj = at.task
                row_ck, row_cl = _resolve_course_meta(exam_courses_by_id, task_obj=t_obj, assignment_obj=asg)
                if ck != 'all' and row_ck != ck:
                    continue
                status_ru = 'На проверке' if st_up in ('SUBMITTED', 'NEEDS_MANUAL_REVIEW') else (
                    'В процессе' if st_up == 'IN_PROGRESS' else (
                        'На доработке' if st_up == 'RETURNED' else 'Не сдано'
                    )
                )
                active_items.append({
                    'date_label': _format_local_dt(getattr(asg, 'deadline', None) or sub.created_at, tz_name),
                    'is_deadline': bool(getattr(asg, 'deadline', None)),
                    'title': asg.title if asg else f'Работа #{sub.assignment_id}',
                    'student_name': sub.student.name if sub.student else '',
                    'work_type_label': WORK_TYPE_LABELS_LONG.get(wt, wt),
                    'course_label': row_cl,
                    'task_id': t_obj.task_id if t_obj else None,
                    'assignment_task_id': int(at.assignment_task_id) if at.assignment_task_id else None,
                    'task_topic': _task_topic_hint(t_obj),
                    **_manual_meta(t_obj),
                    'status_label': status_ru,
                    'link_url': _submission_task_review_url(sub.submission_id, at.assignment_task_id),
                })

    # Lesson reviews (classwork) and non-classwork graded LessonTasks
    lq = apply_active_lesson_user_filter(
        apply_lesson_qa_filter(
            Lesson.query.filter(Lesson.student_id.in_(selected_ids)),
            actor=actor,
        )
    )
    if not admin:
        lq = lq.filter(or_(Lesson.teacher_id == actor.id, Lesson.teacher_id.is_(None)))
    scoped_lesson_ids = [int(l.lesson_id) for l in lq.all() if _in_range(l.lesson_date, start_utc, end_utc)]
    if scoped_lesson_ids:
        lt_rows = (
            LessonTask.query
            .join(Tasks, Tasks.task_id == LessonTask.task_id)
            .options(joinedload(LessonTask.task), joinedload(LessonTask.lesson).joinedload(Lesson.student))
            .filter(LessonTask.lesson_id.in_(scoped_lesson_ids), task_num_filter)
            .all()
        )
        for lt in lt_rows:
            lt_wt = _normalize_work_type(lt.assignment_type or 'homework') or 'homework'
            if wt_filter != 'all' and lt_wt != wt_filter:
                continue
            t_obj = lt.task
            l_obj = lt.lesson
            row_ck, row_cl = _resolve_course_meta(exam_courses_by_id, task_obj=t_obj, lesson_obj=l_obj)
            if ck != 'all' and row_ck != ck:
                continue
            if lt_wt == 'classwork':
                lesson_reviews.append({
                    'date_label': _format_local_dt(getattr(l_obj, 'lesson_date', None) or lt.date_assigned, tz_name),
                    'topic': l_obj.topic if l_obj else f'Урок #{lt.lesson_id}',
                    'student_name': l_obj.student.name if l_obj and l_obj.student else '',
                    'course_label': row_cl,
                    'task_id': t_obj.task_id if t_obj else None,
                    'task_topic': _task_topic_hint(t_obj),
                    **_manual_meta(t_obj),
                    'teacher_comment': (lt.teacher_comment or '').strip(),
                    'status_label': 'Разобрано на уроке',
                    'link_url': f'/lesson/{lt.lesson_id}/room',
                })
            else:
                st = (lt.status or '').strip().lower()
                if (lt.submission_correct is not None) or (st == 'graded'):
                    independent_items.append({
                        'date_label': _format_local_dt(lt.date_assigned, tz_name),
                        'sort_ts': (_to_utc_aware(lt.date_assigned) or datetime.min.replace(tzinfo=timezone.utc)).isoformat(),
                        'title': f"Урок: {l_obj.topic}" if l_obj else f'Урок #{lt.lesson_id}',
                        'student_name': l_obj.student.name if l_obj and l_obj.student else '',
                        'work_type': lt_wt,
                        'work_type_label': WORK_TYPE_LABELS_LONG.get(lt_wt, lt_wt),
                        'course_label': row_cl,
                        'task_id': t_obj.task_id if t_obj else None,
                        'task_topic': _task_topic_hint(t_obj),
                        **_manual_meta(t_obj),
                        'is_correct': bool(lt.submission_correct is True),
                        'status_label': 'Верно' if lt.submission_correct else 'Ошибка',
                        'score': 1 if lt.submission_correct else 0,
                        'max_score': 1,
                        'student_answer': (lt.student_answer or '').strip()[:120],
                        'correct_answer': (getattr(t_obj, 'answer', None) or '').strip()[:120],
                        'link_url': f'/lesson/{lt.lesson_id}/room',
                    })

    # Genuine unlinked trainer AnalyticsEvents ONLY (never homework_manual/homework_teacher_grade)
    if wt_filter == 'all' and selected_user_ids:
        ev_q = AnalyticsEvent.query.filter(
            AnalyticsEvent.user_id.in_(selected_user_ids),
            AnalyticsEvent.submission_id.is_(None),
            AnalyticsEvent.answer_id.is_(None),
            func.lower(func.coalesce(AnalyticsEvent.mode, '')).in_(sorted(GENUINE_TRAINER_MODES)),
        )
        if start_utc is not None:
            ev_q = ev_q.filter(AnalyticsEvent.timestamp >= start_utc)
        if end_utc is not None:
            ev_q = ev_q.filter(AnalyticsEvent.timestamp <= end_utc)
        evs = ev_q.order_by(AnalyticsEvent.timestamp.desc()).limit(200).all()
        ev_tids = list({int(e.task_id) for e in evs if e.task_id})
        ev_tasks = {int(t.task_id): t for t in Tasks.query.filter(Tasks.task_id.in_(ev_tids)).all()} if ev_tids else {}
        for ev in evs:
            if not _is_genuine_trainer_event(ev):
                continue
            t_obj = ev_tasks.get(int(ev.task_id)) if ev.task_id else None
            if t_obj is not None:
                ev_tnum = int(getattr(t_obj, 'task_number', 0) or 0)
            else:
                ev_tnum = int(ev.task_type) if ev.task_type is not None else -1
            if ev_tnum != tnum:
                continue
            row_ck, row_cl = _resolve_course_meta(exam_courses_by_id, task_obj=t_obj)
            if ck != 'all' and row_ck != ck:
                continue
            bf = ev.behavior_flags if isinstance(ev.behavior_flags, dict) else {}
            ev_ans = str(bf.get('answer') or bf.get('student_answer') or '').strip()[:120]
            event_items.append({
                'date_label': _format_local_dt(ev.timestamp, tz_name),
                'task_id': ev.task_id,
                'task_topic': _task_topic_hint(t_obj),
                **_manual_meta(t_obj),
                'course_label': row_cl,
                'is_correct': bool(ev.is_correct),
                'status_label': 'Верно' if ev.is_correct else 'Ошибка',
                'source': _trainer_source_label(getattr(ev, 'mode', None)),
                'student_answer': ev_ans,
                'correct_answer': (getattr(t_obj, 'answer', None) or '').strip()[:120] if t_obj else '',
                'time_spent_sec': getattr(ev, 'time_spent_sec', None),
            })

    independent_items.sort(key=lambda x: x['sort_ts'], reverse=True)
    indep_total = len(independent_items) + len(event_items)
    indep_correct = sum(1 for x in independent_items if x['is_correct']) + sum(1 for x in event_items if x['is_correct'])
    indep_pct = round((indep_correct / indep_total) * 100, 1) if indep_total > 0 else None

    return {
        'course_key': ck,
        'course_label': course_label,
        'task_number': tnum,
        'is_author': tnum == 0,
        'label': 'Авторское' if tnum == 0 else f'№{tnum}',
        'period': period_key,
        'summary': {
            'indep_correct': indep_correct,
            'indep_total': indep_total,
            'indep_pct': indep_pct,
            'lesson_reviews_count': len(lesson_reviews),
            'active_count': len(active_items),
            'trainer_count': len(event_items),
        },
        'independent': independent_items,
        'active_assignments': active_items,
        'lesson_reviews': lesson_reviews,
        'trainer_events': event_items,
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
        if wt['metric_mode'] == 'coverage':
            if wt['has_data']:
                lines.append(f"• {wt['label_long']}: {wt['display_value']} ({wt['subtext']})")
        elif wt['has_data']:
            lines.append(f"• {wt['label_long']}: {wt['avg_pct']}% ({wt['subtext']})")
        elif wt['count_total'] > 0:
            lines.append(f"• {wt['label_long']}: {wt['subtext']}")

    if data['strong_topics']:
        lines.append('')
        lines.append('Сильные номера: ' + ', '.join(f"{t['label']} {t['course_label']} ({t['pct']}%)" for t in data['strong_topics'][:5]))
    if data['problem_topics']:
        lines.append('Требуют отработки: ' + ', '.join(f"{t['label']} {t['course_label']} ({t['pct']}%)" for t in data['problem_topics'][:5]))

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
        'kpi': {
            'attendance_pct': kpi['attendance_pct'],
            'lessons_completed': kpi['lessons_completed'],
            'lessons_finished_total': kpi['lessons_finished_total'],
            'lessons_cancelled': kpi['lessons_cancelled'],
            'lessons_rescheduled': kpi['lessons_rescheduled'],
            'avg_score': kpi['avg_score'],
            'graded_works_count': kpi['graded_works_count'],
            'total_works_count': kpi['total_works_count'],
            'hw_on_time_pct': kpi['hw_on_time_pct'],
            'hw_on_time_count': kpi['hw_on_time_count'],
            'hw_submitted_basis_count': kpi['hw_submitted_basis_count'],
        },
        'work_types_summary': data['work_types_summary'],
        'strong_topics': data['strong_topics'],
        'problem_topics': data['problem_topics'],
        'checkpoints': [
            {
                'title': cp['title'],
                'created_at': cp['created_at'],
                'score_value': cp['score_value'],
                'max_score': cp['max_score'],
                'grade_text': cp['grade_text'],
            }
            for cp in data['checkpoints']
        ],
        'summary_text': '\n'.join(lines),
    }


def render_parent_report_csv(report: dict[str, Any]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=';')
    writer.writerow(['Отчёт для родителя', report.get('period_label', '')])
    writer.writerow([])
    writer.writerow(['Ученик', 'Средний балл %', 'Проведено уроков', 'Перенесено', 'Просроченных ДЗ'])
    for s in report.get('students') or []:
        writer.writerow([
            s.get('name', ''),
            '' if s.get('avg_score') is None else s['avg_score'],
            s.get('lessons_completed', 0),
            s.get('lessons_rescheduled', 0),
            s.get('overdue_count', 0),
        ])
    writer.writerow([])
    writer.writerow(['Тип работы', 'Значение', 'Пояснение'])
    for wt in report.get('work_types_summary') or []:
        writer.writerow([wt.get('label_long', ''), wt.get('display_value', '—'), wt.get('subtext', '')])
    writer.writerow([])
    writer.writerow(['Контрольная точка', 'Дата', 'Балл', 'Макс.', 'Оценка'])
    for cp in report.get('checkpoints') or []:
        writer.writerow([
            cp.get('title', ''),
            cp.get('created_at', ''),
            '' if cp.get('score_value') is None else cp['score_value'],
            '' if cp.get('max_score') is None else cp['max_score'],
            cp.get('grade_text', ''),
        ])
    return '\ufeff' + buf.getvalue()
