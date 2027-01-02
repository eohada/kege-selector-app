"""Unified RBAC Universal Search Engine for BooStudy (v3.51.2).

Single fast, multi-token, role-aware, QA-filter-aware search core powering:
1. Command palette (Ctrl+K / Cmd+K) in topbar and /admin/*
2. BooLinks (`[[type:id|Label]]`) rich-chip inline picker & hover previews
3. Backwards-compatible `/api/global-search` endpoint

Strict invariants:
- Inactive users (`User.is_active == False`) and inactive students NEVER appear.
- Staff/system accounts (`creator`, `admin`, `chief_admin`, `tutor`, `teacher`) NEVER appear as students.
- Global QA visibility mode (`real` | `qa` | `all`) is strictly enforced across EVERY entity & preview.
- Tutor A NEVER sees Tutor B's students, lessons, assignments, manual tasks, notes, or requests.
- Students and parents NEVER see admin pages, private teacher notes, hidden materials, draft theory, or foreign students.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import has_request_context
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased, joinedload

from app.family_comments import FamilyLearningComment
from app.models import (
    Answer,
    Assignment,
    AssignmentTask,
    CallRequest,
    Course,
    Enrollment,
    Lesson,
    LessonOutcome,
    LibraryMaterial,
    MaterialAsset,
    SchoolGroup,
    Student,
    StudentDiagnosticCheckpoint,
    StudentTheoryAccess,
    StudentWorkspaceFile,
    Submission,
    TaskTemplate,
    Tasks,
    TeacherStudent,
    TeacherStudentNote,
    TeacherStudentNoteItem,
    TheoryBlock,
    User,
    db,
)
from app.utils.qa_visibility import (
    QA_MODE_ALL,
    QA_MODE_QA,
    QA_MODE_REAL,
    apply_active_lesson_user_filter,
    apply_active_student_user_filter,
    apply_assignment_qa_filter,
    apply_group_qa_filter,
    apply_lesson_qa_filter,
    apply_student_qa_filter,
    get_qa_visibility_mode,
    is_lesson_qa,
    is_student_qa,
    student_qa_clause,
)
from app.utils.relationship_scope import (
    get_visible_student_pk_ids_for_user,
    is_creator_or_admin,
)
from app.utils.timezone import canonical_timezone_name, to_viewer_tz

# ---------------------------------------------------------------------------
# Constants & text/math/time helpers
# ---------------------------------------------------------------------------

_STAFF_ROLES = ('creator', 'admin', 'chief_admin', 'tutor', 'teacher')

_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')
_HASH_ID_RE = re.compile(r'#(\d+)')
_NUM_RE = re.compile(r'(?:№\s*(\d+)|(?:^|\s)номер\s+(\d+))', re.IGNORECASE)
_ISO_DATE_RE = re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b')
_RU_DATE_RE = re.compile(r'\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b')
_FRAC_RE = re.compile(r'\\d?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}')
_SQRT_RE = re.compile(r'\\sqrt\s*\{([^{}]*)\}')
_CMD_TEXT_MAP = [
    (r'\\cdot', '·'),
    (r'\\times', '×'),
    (r'\\div', '÷'),
    (r'\\pm', '±'),
    (r'\\mp', '∓'),
    (r'\\leq?', '≤'),
    (r'\\geq?', '≥'),
    (r'\\neq?', '≠'),
    (r'\\approx', '≈'),
    (r'\\infty', '∞'),
    (r'\\pi\b', 'π'),
    (r'\\alpha\b', 'α'),
    (r'\\beta\b', 'β'),
    (r'\\gamma\b', 'γ'),
    (r'\\phi\b', 'φ'),
    (r'\\varphi\b', 'φ'),
    (r'\\theta\b', 'θ'),
    (r'\\lambda\b', 'λ'),
    (r'\\omega\b', 'ω'),
    (r'\\Delta\b', 'Δ'),
    (r'\\rightarrow|\\to\b', '→'),
    (r'\\Rightarrow', '⇒'),
    (r'\\in\b', '∈'),
    (r'\\notin\b', '∉'),
    (r'\\cup\b', '∪'),
    (r'\\cap\b', '∩'),
    (r'\\left|\\right', ''),
    (r'\\quad|\\qquad|\\,|\\;|\\!', ' '),
    (r'\\text\s*\{([^{}]*)\}', r'\1'),
    (r'\\mathrm\s*\{([^{}]*)\}', r'\1'),
    (r'\\mathbf\s*\{([^{}]*)\}', r'\1'),
    (r'\\(cos|sin|tan|tg|ctg|cot|log|ln|lg|lim|max|min)\b', r'\1'),
]
_SUP_MAP = {'0': '⁰', '1': '¹', '2': '²', '3': '³', '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹'}
_SUB_MAP = {'0': '₀', '1': '₁', '2': '₂', '3': '₃', '4': '₄', '5': '₅', '6': '₆', '7': '₇', '8': '₈', '9': '₉'}

ASSIGNMENT_TYPE_LABELS: dict[str, str] = {
    'homework': 'ДЗ',
    'manual_review': 'ДЗ (ручн.)',
    'classwork': 'Классная',
    'test': 'Контрольная',
    'control': 'Контрольная',
    'exam': 'Пробник',
    'practice': 'Практика',
    'smart_trainer': 'Тренажёр',
    'trainer': 'Тренажёр',
}

_PAGE_TO_BROWSE_CATEGORY: dict[str, str] = {
    'schedule': 'lessons',
    'parent_schedule': 'lessons',
    'assignments': 'assignments',
    'submissions': 'assignments',
    'parent_assignments': 'assignments',
    'reviews_queue': 'assignments',
    'analytics_360': 'analytics',
    'student_analytics': 'analytics',
    'parent_progress': 'analytics',
    'theory_manage': 'theory',
    'theory': 'theory',
    'courses': 'theory',
    'library': 'files',
    'storage': 'files',
    'workspace_files': 'files',
    'students': 'students',
    'groups': 'students',
    'task_bank': 'tasks',
    'templates': 'files',
    'requests': 'requests',
    'family_comments': 'notes',
}


def _strip_html(raw: str | None, limit: int = 160) -> str:
    if not raw:
        return ''
    text = html.unescape(_TAG_RE.sub(' ', str(raw)))
    text = _WS_RE.sub(' ', text).strip()
    if len(text) > limit:
        return text[: limit - 1].rstrip() + '…'
    return text


def _clean_math_snippet(raw: str | None, max_len: int = 130) -> str:
    """Convert HTML + LaTeX into a clean, readable preview without broken commands or raw $$."""
    if not raw:
        return ''
    s = html.unescape(_TAG_RE.sub(' ', str(raw)))
    s = s.replace('$$', ' ').replace('\\[', ' ').replace('\\]', ' ').replace('\\(', ' ').replace('\\)', ' ')
    # Repeatedly unwrap simple \frac and \sqrt
    for _ in range(3):
        ns = _FRAC_RE.sub(r'(\1)/(\2)', s)
        ns = _SQRT_RE.sub(r'√(\1)', ns)
        if ns == s:
            break
        s = ns
    for pat, repl in _CMD_TEXT_MAP:
        s = re.sub(pat, repl, s)
    s = re.sub(r'\^(\d)', lambda m: _SUP_MAP.get(m.group(1), '^' + m.group(1)), s)
    s = re.sub(r'_(\d)', lambda m: _SUB_MAP.get(m.group(1), '_' + m.group(1)), s)
    s = re.sub(r'\^\{([^{}]{1,4})\}', r'^\1', s)
    s = re.sub(r'_\{([^{}]{1,4})\}', r'_\1', s)
    s = s.replace('$', ' ').replace('{', '').replace('}', '')
    # Strip any remaining raw \cmd tokens cleanly
    s = re.sub(r'\\[a-zA-Z]+', '', s)
    s = _WS_RE.sub(' ', s).strip()
    if len(s) > max_len:
        cut = s[:max_len]
        if ' ' in cut[max_len // 2:]:
            cut = cut.rsplit(' ', 1)[0]
        return cut.rstrip(' ,.;:-(\\') + '…'
    return s


def _viewer_tz_name(user: User | None) -> str:
    if user is not None:
        prof = getattr(user, 'profile', None)
        if prof and getattr(prof, 'timezone', None):
            return canonical_timezone_name(prof.timezone)
        if getattr(user, 'timezone', None):
            return canonical_timezone_name(user.timezone)
    return canonical_timezone_name(None)


def _fmt_local_dt(dt: datetime | None, tz_name: str, fmt: str = '%d.%m.%Y %H:%M') -> str:
    if not dt:
        return ''
    try:
        local = to_viewer_tz(dt, tz_name)
        return local.strftime(fmt) if local else ''
    except Exception:
        return dt.strftime(fmt)


def _fmt_local_date(dt: datetime | None, tz_name: str) -> str:
    return _fmt_local_dt(dt, tz_name, '%d.%m.%Y')


def _theory_is_published(content: str | None) -> bool:
    text = (content or '').strip()
    if text.startswith('<!--status:draft-->'):
        return False
    if text.startswith('<!--status:published-->'):
        return True
    return bool(text)


def _extract_lesson_outcome_preview(lesson: Lesson) -> str:
    """Return a clean short preview of lesson outcome, stripping any _os_* or JSON metadata."""
    rs = lesson.review_summaries if isinstance(lesson.review_summaries, dict) else {}
    studio = rs.get('_studio') if isinstance(rs.get('_studio'), dict) else {}
    outcome = studio.get('outcome') if isinstance(studio.get('outcome'), dict) else {}
    parts: list[str] = []
    completed = outcome.get('completed') or []
    if isinstance(completed, list) and completed:
        txt = ', '.join(str(x).strip() for x in completed[:3] if str(x).strip())
        if txt:
            parts.append(f'Освоено: {txt}')
    elif isinstance(completed, str) and completed.strip():
        parts.append(f'Освоено: {completed.strip()}')
    if not parts:
        repeat = outcome.get('repeat') or []
        if isinstance(repeat, list) and repeat:
            txt = ', '.join(str(x).strip() for x in repeat[:2] if str(x).strip())
            if txt:
                parts.append(f'Повторить: {txt}')
    if not parts and lesson.notes:
        cleaned = str(lesson.notes).strip()
        if not cleaned.startswith('{') and '_os_' not in cleaned[:30]:
            # Remove legacy duplicated header prefix for readability
            cleaned = re.sub(r'^Итог индивидуального урока:\s*', '', cleaned).strip()
            parts.append(cleaned)
    raw = ' · '.join(parts)
    if not raw or raw.startswith('{') or '_os_' in raw:
        return ''
    return _strip_html(raw, 115)


def _assignment_type_label(raw: str | None) -> str:
    key = str(raw or '').strip().lower()
    return ASSIGNMENT_TYPE_LABELS.get(key, 'Работа')


def _lesson_status_meta(lesson: Lesson) -> tuple[str, str]:
    st = str(getattr(lesson, 'status', '') or '').strip().lower()
    if st == 'completed':
        return 'Проведён', 'emerald'
    if st == 'in_progress':
        return 'Идёт', 'emerald'
    if st == 'cancelled':
        return 'Отменён', 'rose'
    if st == 'missed':
        return 'Пропущен', 'rose'
    if st == 'rescheduled' or getattr(lesson, 'is_rescheduled', False):
        return 'Перенесён', 'sky'
    return 'Запланирован', 'amber'


# ---------------------------------------------------------------------------
# Role, QA & RBAC helpers
# ---------------------------------------------------------------------------

def _get_effective_role(user: User | None) -> str:
    if not user or not getattr(user, 'is_active', False):
        return ''
    if has_request_context():
        try:
            from app.auth.rbac_utils import get_active_role
            active = str(get_active_role() or '').strip().lower()
            if active in {'creator', 'chief_admin', 'admin', 'tutor', 'teacher', 'parent', 'student'}:
                return 'tutor' if active == 'teacher' else active
        except Exception:
            pass
    try:
        if user.is_creator():
            return 'creator'
        if user.is_admin() or getattr(user, 'is_chief_admin', lambda: False)():
            return 'admin'
        if user.is_tutor():
            return 'tutor'
        if user.is_parent():
            return 'parent'
        if user.is_student():
            return 'student'
    except Exception:
        pass
    r = str(getattr(user, 'role', '') or '').strip().lower()
    return 'tutor' if r == 'teacher' else r


def is_admin_viewer(user: User | None) -> bool:
    role = _get_effective_role(user)
    if role in {'student', 'parent'}:
        return False
    return is_creator_or_admin(user) and role not in {'student', 'parent'}


def is_teacher_like(user: User | None) -> bool:
    return _get_effective_role(user) in {'tutor', 'admin', 'chief_admin', 'creator'}


def is_student_viewer(user: User | None) -> bool:
    return _get_effective_role(user) == 'student'


def is_parent_viewer(user: User | None) -> bool:
    return _get_effective_role(user) == 'parent'


def _exclude_staff_students(query):
    """Never return creator/admin/tutor accounts as Student profiles in search."""
    su = aliased(User)
    is_staff = exists().where(and_(
        su.id == Student.user_id,
        su.role.in_(_STAFF_ROLES),
    ))
    return query.filter(or_(Student.user_id.is_(None), ~is_staff))


def _active_student_query(user: User, *, exclude_staff: bool = True):
    q = apply_active_student_user_filter(
        apply_student_qa_filter(
            Student.query.filter(Student.is_active.is_(True)),
            actor=user,
        )
    )
    if exclude_staff:
        q = _exclude_staff_students(q)
    return q


def _filter_by_student_qa(query, student_fk_col, actor: User):
    """Apply active QA visibility mode (`real`|`qa`|`all`) to any table referencing Students.student_id."""
    mode = get_qa_visibility_mode(actor)
    if mode == QA_MODE_ALL:
        return query
    st_alias = aliased(Student)
    qa_expr = student_qa_clause(QA_MODE_QA, student_model=st_alias)
    has_qa_student = exists().where(and_(st_alias.student_id == student_fk_col, qa_expr))
    if mode == QA_MODE_QA:
        return query.filter(has_qa_student)
    return query.filter(~has_qa_student)


def get_scoped_student_pks(user: User | None) -> list[int] | None:
    """Return None if admin/creator (unrestricted across active real/QA-filtered students), else active PK list."""
    if not user or not getattr(user, 'is_active', False):
        return []
    if is_admin_viewer(user):
        return None
    pks = get_visible_student_pk_ids_for_user(user, include_inactive=False)
    if not pks:
        return []
    rows = (
        _active_student_query(user, exclude_staff=False)
        .with_entities(Student.student_id)
        .filter(Student.student_id.in_(pks))
        .all()
    )
    return sorted({int(r[0]) for r in rows if r[0] is not None})


def can_access_student_record(user: User | None, student_id: int) -> Student | None:
    if not user or not getattr(user, 'is_active', False) or not student_id:
        return None
    pks = get_scoped_student_pks(user)
    if pks is not None and int(student_id) not in pks:
        return None
    return _active_student_query(user, exclude_staff=False).filter(Student.student_id == int(student_id)).first()


def can_access_lesson_record(user: User | None, lesson_id: int) -> Lesson | None:
    if not user or not getattr(user, 'is_active', False) or not lesson_id:
        return None
    q = apply_active_lesson_user_filter(
        apply_lesson_qa_filter(
            Lesson.query.options(joinedload(Lesson.student)).filter(Lesson.lesson_id == int(lesson_id)),
            actor=user,
        )
    )
    if not is_admin_viewer(user):
        role = _get_effective_role(user)
        if role == 'tutor':
            q = q.filter(Lesson.teacher_id == int(user.id))
        else:
            pks = get_scoped_student_pks(user) or []
            if not pks:
                return None
            q = q.filter(Lesson.student_id.in_(pks))
    return q.first()


def can_access_assignment_record(user: User | None, assignment_id: int) -> Assignment | None:
    if not user or not getattr(user, 'is_active', False) or not assignment_id:
        return None
    q = apply_assignment_qa_filter(
        Assignment.query.filter(Assignment.assignment_id == int(assignment_id)),
        actor=user,
    )
    if not is_admin_viewer(user):
        role = _get_effective_role(user)
        if role == 'tutor':
            q = q.filter(Assignment.created_by_id == int(user.id))
        else:
            pks = get_scoped_student_pks(user) or []
            if not pks:
                return None
            sub_exists = exists().where(and_(
                Submission.assignment_id == Assignment.assignment_id,
                Submission.student_id.in_(pks),
                Submission.status != 'REVOKED',
            ))
            q = q.filter(sub_exists)
    return q.first()


def _is_manual_task(task: Tasks) -> bool:
    return bool(
        (task.bank_origin or '').strip().lower() == 'manual'
        or str(task.site_task_id or '').startswith('manual:')
    )


def can_access_task_record(user: User | None, task_id: int) -> Tasks | None:
    if not user or not getattr(user, 'is_active', False) or not task_id or not is_teacher_like(user):
        return None
    task = Tasks.query.options(joinedload(Tasks.course)).filter(
        Tasks.task_id == int(task_id),
        Tasks.is_active.is_(True),
        Tasks.ingest_status != 'retired_2027',
    ).first()
    if not task:
        return None
    if _is_manual_task(task) and not is_admin_viewer(user) and task.created_by_id != int(user.id):
        return None
    return task


def can_access_theory_record(user: User | None, block_id: int) -> TheoryBlock | None:
    if not user or not getattr(user, 'is_active', False) or not block_id:
        return None
    block = TheoryBlock.query.options(joinedload(TheoryBlock.course)).filter(TheoryBlock.id == int(block_id)).first()
    if not block:
        return None
    if is_teacher_like(user):
        return block
    if not _theory_is_published(block.content) or not block.course or not block.course.is_active:
        return None
    pks = get_scoped_student_pks(user) or []
    if pks:
        denied = StudentTheoryAccess.query.filter(
            StudentTheoryAccess.student_id.in_(pks),
            StudentTheoryAccess.task_number == block.task_number,
            or_(StudentTheoryAccess.course_id == block.course_id, StudentTheoryAccess.course_id.is_(None)),
            StudentTheoryAccess.can_view.is_(False),
        ).first()
        if denied:
            return None
    return block


def _student_tutor_ids(user: User) -> list[int]:
    pks = get_scoped_student_pks(user) or []
    if not pks:
        return []
    st_rows = db.session.query(Student.student_id, Student.user_id, Student.mentor_id).filter(Student.student_id.in_(pks)).all()
    user_ids = [int(r[1]) for r in st_rows if r[1] is not None]
    t_ids: set[int] = {int(r[2]) for r in st_rows if r[2] is not None}
    if user_ids:
        for (tid,) in db.session.query(TeacherStudent.teacher_id).filter(TeacherStudent.student_id.in_(user_ids)).all():
            if tid:
                t_ids.add(int(tid))
        for (tid,) in db.session.query(Enrollment.tutor_id).filter(Enrollment.student_id.in_(user_ids)).all():
            if tid:
                t_ids.add(int(tid))
    for (tid,) in db.session.query(Lesson.teacher_id).filter(Lesson.student_id.in_(pks), Lesson.teacher_id.isnot(None)).distinct().all():
        if tid:
            t_ids.add(int(tid))
    return sorted(t_ids)


def can_access_library_material_record(user: User | None, mat_id: int) -> LibraryMaterial | None:
    if not user or not getattr(user, 'is_active', False) or not mat_id:
        return None
    mat = db.session.get(LibraryMaterial, int(mat_id))
    if not mat:
        return None
    if is_admin_viewer(user):
        return mat
    if _get_effective_role(user) == 'tutor':
        return mat if mat.teacher_id == int(user.id) else None
    if not mat.is_visible_to_students:
        return None
    return mat if mat.teacher_id in _student_tutor_ids(user) else None


def can_access_material_asset_record(user: User | None, asset_id: int) -> MaterialAsset | None:
    if not user or not getattr(user, 'is_active', False) or not asset_id or not is_teacher_like(user):
        return None
    asset = MaterialAsset.query.filter(MaterialAsset.asset_id == int(asset_id), MaterialAsset.is_active.is_(True)).first()
    if not asset:
        return None
    if is_admin_viewer(user) or asset.owner_user_id == int(user.id) or asset.visibility == 'shared':
        return asset
    return None


def can_access_workspace_file_record(user: User | None, file_id: int) -> StudentWorkspaceFile | None:
    if not user or not getattr(user, 'is_active', False) or not file_id:
        return None
    wf = db.session.get(StudentWorkspaceFile, int(file_id))
    if not wf:
        return None
    if is_admin_viewer(user) or wf.user_id == int(user.id):
        return wf
    pks = get_scoped_student_pks(user) or []
    if not pks:
        return None
    allowed_uids = {
        int(row[0])
        for row in _active_student_query(user, exclude_staff=False)
        .with_entities(Student.user_id)
        .filter(Student.student_id.in_(pks), Student.user_id.isnot(None))
        .all()
        if row[0] is not None
    }
    return wf if int(wf.user_id) in allowed_uids else None


def can_access_note_item_record(user: User | None, note_key: str) -> tuple[str, Any, int] | None:
    if not user or not getattr(user, 'is_active', False) or not is_teacher_like(user):
        return None
    key = str(note_key or '').strip()
    admin = is_admin_viewer(user)
    if key.startswith('pair-') and key[5:].isdigit():
        row = db.session.get(TeacherStudentNote, int(key[5:]))
        if not row or not (row.notes or '').strip():
            return None
        if not admin and row.teacher_id != int(user.id):
            return None
        if not can_access_student_record(user, int(row.student_id)):
            return None
        return ('pair', row, int(row.student_id))
    raw = key[5:] if key.startswith('item-') else key
    if not raw.isdigit():
        return None
    item = db.session.get(TeacherStudentNoteItem, int(raw))
    if not item or item.deleted_at is not None:
        return None
    if not admin and item.teacher_id != int(user.id):
        return None
    if not can_access_student_record(user, int(item.student_id)):
        return None
    return ('item', item, int(item.student_id))


def can_access_family_comment_record(user: User | None, comment_id: int) -> FamilyLearningComment | None:
    if not user or not getattr(user, 'is_active', False) or not comment_id:
        return None
    fc = db.session.get(FamilyLearningComment, int(comment_id))
    if not fc or fc.revoked_at is not None:
        return None
    if not can_access_student_record(user, int(fc.student_id)):
        return None
    if is_admin_viewer(user):
        return fc
    if _get_effective_role(user) == 'tutor':
        return fc if fc.author_id == int(user.id) else None
    pks = get_scoped_student_pks(user) or []
    return fc if int(fc.student_id) in pks else None


def can_access_checkpoint_record(user: User | None, cp_id: int) -> StudentDiagnosticCheckpoint | None:
    if not user or not getattr(user, 'is_active', False) or not cp_id:
        return None
    cp = StudentDiagnosticCheckpoint.query.options(
        joinedload(StudentDiagnosticCheckpoint.student),
        joinedload(StudentDiagnosticCheckpoint.course),
    ).filter(StudentDiagnosticCheckpoint.checkpoint_id == int(cp_id)).first()
    if not cp or not can_access_student_record(user, int(cp.student_id)):
        return None
    if not is_admin_viewer(user) and _get_effective_role(user) == 'tutor':
        if cp.created_by_user_id is not None and cp.created_by_user_id != int(user.id):
            return None
    return cp


def can_access_call_request_record(user: User | None, req_id: int) -> CallRequest | None:
    if not user or not getattr(user, 'is_active', False) or not req_id:
        return None
    req = CallRequest.query.options(joinedload(CallRequest.student)).filter(CallRequest.id == int(req_id)).first()
    if not req or not can_access_student_record(user, int(req.student_id)):
        return None
    if is_admin_viewer(user):
        return req
    if _get_effective_role(user) in {'student', 'parent'}:
        pks = get_scoped_student_pks(user) or []
        return req if (req.created_by_user_id == int(user.id) or int(req.student_id) in pks) else None
    return req


def can_access_group_record(user: User | None, group_id: int) -> SchoolGroup | None:
    if not user or not getattr(user, 'is_active', False) or not is_teacher_like(user) or not group_id:
        return None
    grp = apply_group_qa_filter(SchoolGroup.query.filter(SchoolGroup.group_id == int(group_id)), actor=user).first()
    if not grp:
        return None
    if is_admin_viewer(user) or grp.owner_user_id == int(user.id):
        return grp
    return None


def can_access_template_record(user: User | None, tpl_id: int) -> TaskTemplate | None:
    if not user or not getattr(user, 'is_active', False) or not is_teacher_like(user) or not tpl_id:
        return None
    tpl = db.session.get(TaskTemplate, int(tpl_id))
    if not tpl or not tpl.is_active:
        return None
    if is_admin_viewer(user) or tpl.created_by == int(user.id) or (not tpl.is_draft and tpl.is_featured):
        return tpl
    return None


# ---------------------------------------------------------------------------
# Role pages & categories
# ---------------------------------------------------------------------------

def get_role_pages(user: User | None) -> list[dict[str, Any]]:
    role = _get_effective_role(user)
    if not role:
        return []
    if role == 'parent':
        return [
            {'id': 'parent_dashboard', 'title': 'Обзор обучения', 'subtitle': 'Кабинет родителя', 'url': '/parents/dashboard', 'icon': 'ph-house', 'keywords': 'главная обзор дашборд родитель'},
            {'id': 'parent_schedule', 'title': 'Расписание и уроки', 'subtitle': 'Ближайшие и прошедшие занятия', 'url': '/parents/schedule', 'icon': 'ph-calendar-blank', 'keywords': 'расписание календарь уроки занятия'},
            {'id': 'parent_assignments', 'title': 'Домашние задания', 'subtitle': 'Работы и дедлайны', 'url': '/parents/assignments', 'icon': 'ph-check-square', 'keywords': 'дз домашние задания работы проверки'},
            {'id': 'parent_progress', 'title': 'Успеваемость', 'subtitle': 'Динамика и оценки', 'url': '/parents/progress', 'icon': 'ph-chart-line-up', 'keywords': 'успеваемость аналитика прогресс оценки баллы'},
            {'id': 'parent_finances', 'title': 'Финансы', 'subtitle': 'Баланс и история оплат', 'url': '/parents/finances', 'icon': 'ph-wallet', 'keywords': 'финансы баланс оплата уроков платежи'},
            {'id': 'family_comments', 'title': 'Комментарии от преподавателя', 'subtitle': 'Опубликованные заметки семье', 'url': '/family/learning-comments', 'icon': 'ph-chat-circle-text', 'keywords': 'комментарии отзывы обратная связь преподаватель'},
            {'id': 'profile', 'title': 'Профиль и уведомления', 'subtitle': 'Настройки аккаунта и Telegram', 'url': '/workspace/profile', 'icon': 'ph-user-circle', 'keywords': 'профиль настройки аккаунт telegram часовой пояс'},
            {'id': 'parent_faq', 'title': 'Справка', 'subtitle': 'Частые вопросы', 'url': '/parents/faq', 'icon': 'ph-question', 'keywords': 'справка помощь faq вопросы'},
        ]
    if role == 'student':
        st_id = user.student_profile.student_id if (user and getattr(user, 'student_profile', None)) else None
        pages = [
            {'id': 'dashboard', 'title': 'Главная', 'subtitle': 'Учебное пространство', 'url': '/dashboard', 'icon': 'ph-house', 'keywords': 'главная дашборд обзор'},
            {'id': 'submissions', 'title': 'Мои задания', 'subtitle': 'Домашние, контрольные и пробники', 'url': '/submissions', 'icon': 'ph-check-square', 'keywords': 'задания дз работы тесты пробники'},
            {'id': 'theory', 'title': 'Теория', 'subtitle': 'Справочные материалы и конспекты', 'url': '/theory', 'icon': 'ph-notebook', 'keywords': 'теория конспекты уроки правила'},
            {'id': 'storage', 'title': 'Хранилище', 'subtitle': 'Файлы и материалы от преподавателя', 'url': '/storage', 'icon': 'ph-folder-simple', 'keywords': 'хранилище файлы памятки документы'},
            {'id': 'schedule', 'title': 'Расписание', 'subtitle': 'Календарь занятий', 'url': '/schedule', 'icon': 'ph-calendar-blank', 'keywords': 'расписание календарь уроки занятия'},
            {'id': 'profile', 'title': 'Профиль и настройки', 'subtitle': 'Аккаунт, часовой пояс, уведомления', 'url': '/workspace/profile', 'icon': 'ph-user-circle', 'keywords': 'профиль настройки аккаунт telegram часовой пояс'},
        ]
        if st_id:
            pages.append({
                'id': 'student_analytics',
                'title': 'Моя аналитика',
                'subtitle': 'Статистика и прогресс по заданиям',
                'url': f'/student/{st_id}/analytics',
                'icon': 'ph-chart-line-up',
                'keywords': 'аналитика прогресс статистика баллы',
            })
        return pages

    pages = [
        {'id': 'dashboard', 'title': 'Главная', 'subtitle': 'Рабочий дашборд преподавателя', 'url': '/dashboard', 'icon': 'ph-house', 'keywords': 'главная дашборд обзор'},
        {'id': 'students', 'title': 'Ученики', 'subtitle': 'Список учеников и групп', 'url': '/teacher/students', 'icon': 'ph-users', 'keywords': 'ученики список карточки студенты'},
        {'id': 'groups', 'title': 'Группы', 'subtitle': 'Мини-группы и классы', 'url': '/groups', 'icon': 'ph-users-three', 'keywords': 'группы классы состав мини-группа'},
        {'id': 'assignments', 'title': 'Задания и работы', 'subtitle': 'ДЗ, контрольные, пробники и проверка', 'url': '/assignments', 'icon': 'ph-check-square', 'keywords': 'задания работы дз контрольная пробник проверка'},
        {'id': 'reviews_queue', 'title': 'Очередь проверки', 'subtitle': 'Сданные работы на проверке', 'url': '/reviews/queue', 'icon': 'ph-clipboard-text', 'keywords': 'очередь проверка сдачи ревью'},
        {'id': 'task_bank', 'title': 'Банк задач', 'subtitle': 'Поиск, создание и подбор заданий', 'url': '/task-generator/bank', 'icon': 'ph-books', 'keywords': 'банк задач генератор задания фипи авторские'},
        {'id': 'templates', 'title': 'Шаблоны работ', 'subtitle': 'Готовые наборы заданий', 'url': '/templates', 'icon': 'ph-stack', 'keywords': 'шаблоны наборы вариантов библиотека'},
        {'id': 'theory_manage', 'title': 'Теория', 'subtitle': 'Управление теоретическими блоками', 'url': '/theory/manage', 'icon': 'ph-notebook', 'keywords': 'теория конспекты справочник блоки'},
        {'id': 'analytics_360', 'title': 'Аналитика 360°', 'subtitle': 'Матрица, посещаемость, досье, отчёт семье', 'url': '/teacher/analytics', 'icon': 'ph-chart-line-up', 'keywords': 'аналитика 360 матрица досье контрольные точки посещаемость отчёт семье'},
        {'id': 'schedule', 'title': 'Расписание', 'subtitle': 'Календарь и слоты занятий', 'url': '/schedule', 'icon': 'ph-calendar-blank', 'keywords': 'расписание календарь уроки слоты'},
        {'id': 'requests', 'title': 'Обращения', 'subtitle': 'Заявки на созвон и перенос уроков', 'url': '/requests', 'icon': 'ph-tray', 'keywords': 'обращения заявки созвон перенос inbox'},
        {'id': 'library', 'title': 'Файлы и библиотека', 'subtitle': 'Материалы, памятки и раздатки', 'url': '/library', 'icon': 'ph-folder', 'keywords': 'файлы библиотека памятки материалы документы хранилище'},
        {'id': 'workspace_files', 'title': 'Файлы воркспейса', 'subtitle': 'Загруженные рабочие файлы', 'url': '/workspace/files', 'icon': 'ph-file-code', 'keywords': 'воркспейс файлы код решения'},
        {'id': 'courses', 'title': 'Учебные программы и курсы', 'subtitle': 'Траектории и шаблоны программ', 'url': '/courses', 'icon': 'ph-graduation-cap', 'keywords': 'курсы программы траектории'},
        {'id': 'sandbox', 'title': 'Рабочие пространства', 'subtitle': 'Интерактивные доски и песочницы', 'url': '/sandbox', 'icon': 'ph-app-window', 'keywords': 'пространства песочница sandbox доски'},
        {'id': 'profile', 'title': 'Профиль и настройки', 'subtitle': 'Аккаунт, часовой пояс, уведомления', 'url': '/workspace/profile', 'icon': 'ph-user-circle', 'keywords': 'профиль настройки аккаунт telegram часовой пояс'},
    ]
    if role == 'creator':
        pages.append({'id': 'guest_sessions', 'title': 'Гостевые сессии', 'subtitle': 'Временные ссылки для гостей', 'url': '/teacher/guest-sessions', 'icon': 'ph-link-simple', 'keywords': 'гостевые сессии ссылки демо'})
    if is_admin_viewer(user):
        pages.extend([
            {'id': 'admin_users', 'title': 'Админ · Пользователи', 'subtitle': 'Управление аккаунтами и ролями', 'url': '/admin/users', 'icon': 'ph-users-three', 'keywords': 'админ пользователи роли блокировка'},
            {'id': 'admin_ai_lab', 'title': 'Админ · AI Lab', 'subtitle': 'ИИ-лаборатория и импорт', 'url': '/admin/ai-lab', 'icon': 'ph-flask', 'keywords': 'админ ai lab импорт генерация'},
            {'id': 'admin_permissions', 'title': 'Админ · Права доступа', 'subtitle': 'Матрица RBAC разрешений', 'url': '/admin/permissions', 'icon': 'ph-key', 'keywords': 'админ права доступ rbac permissions'},
            {'id': 'admin_audit', 'title': 'Админ · Аудит', 'subtitle': 'Журнал действий системы', 'url': '/admin/audit', 'icon': 'ph-scroll', 'keywords': 'админ аудит логи события'},
            {'id': 'admin_promocodes', 'title': 'Админ · Промокоды', 'subtitle': 'Скидки и коды доступа', 'url': '/admin/promocodes', 'icon': 'ph-ticket', 'keywords': 'админ промокоды скидки'},
            {'id': 'admin_tariffs', 'title': 'Админ · Тарифы', 'subtitle': 'Тарифные планы и подписки', 'url': '/admin/tariffs', 'icon': 'ph-credit-card', 'keywords': 'админ тарифы подписки биллинг'},
            {'id': 'admin_testers', 'title': 'Админ · Тестировщики', 'subtitle': 'Управление QA-доступом', 'url': '/admin/testers', 'icon': 'ph-shield-check', 'keywords': 'админ тестировщики qa'},
            {'id': 'admin_tester_entities', 'title': 'Админ · Тренажёры', 'subtitle': 'QA-сущности тренажёров', 'url': '/admin/tester-entities', 'icon': 'ph-game-controller', 'keywords': 'админ тренажеры qa'},
            {'id': 'admin_topics', 'title': 'Админ · Темы задач', 'subtitle': 'Классификатор тем экзамена', 'url': '/admin/topics', 'icon': 'ph-folder-star', 'keywords': 'админ темы задач классификатор'},
            {'id': 'admin_task_formator', 'title': 'Админ · Формирователь', 'subtitle': 'Редактор и разметка задач', 'url': '/admin/task-formator', 'icon': 'ph-pencil-line', 'keywords': 'админ формирователь задачи'},
            {'id': 'admin_diagnostics', 'title': 'Админ · Диагностика', 'subtitle': 'Состояние системы и сервисов', 'url': '/admin/diagnostics', 'icon': 'ph-wrench', 'keywords': 'админ диагностика здоровье система'},
            {'id': 'admin_telegram_links', 'title': 'Админ · Telegram-привязки', 'subtitle': 'Связанные аккаунты Telegram', 'url': '/admin/telegram-links', 'icon': 'ph-telegram-logo', 'keywords': 'админ telegram привязки бот'},
        ])
    return pages


def get_available_categories(user: User | None) -> list[dict[str, str]]:
    role = _get_effective_role(user)
    if not role:
        return []
    if role == 'student':
        return [
            {'key': 'all', 'label': 'Всё'},
            {'key': 'pages', 'label': 'Разделы'},
            {'key': 'lessons', 'label': 'Уроки'},
            {'key': 'assignments', 'label': 'Работы'},
            {'key': 'analytics', 'label': 'Аналитика'},
            {'key': 'theory', 'label': 'Теория'},
            {'key': 'files', 'label': 'Файлы'},
        ]
    if role == 'parent':
        return [
            {'key': 'all', 'label': 'Всё'},
            {'key': 'pages', 'label': 'Разделы'},
            {'key': 'students', 'label': 'Ученики'},
            {'key': 'lessons', 'label': 'Уроки'},
            {'key': 'assignments', 'label': 'Работы'},
            {'key': 'analytics', 'label': 'Аналитика'},
            {'key': 'notes', 'label': 'Комментарии'},
            {'key': 'requests', 'label': 'Обращения'},
        ]
    return [
        {'key': 'all', 'label': 'Всё'},
        {'key': 'students', 'label': 'Ученики'},
        {'key': 'lessons', 'label': 'Уроки'},
        {'key': 'assignments', 'label': 'Работы'},
        {'key': 'tasks', 'label': 'Задачи'},
        {'key': 'analytics', 'label': 'Аналитика'},
        {'key': 'theory', 'label': 'Теория'},
        {'key': 'files', 'label': 'Файлы'},
        {'key': 'notes', 'label': 'Заметки'},
        {'key': 'requests', 'label': 'Обращения'},
        {'key': 'pages', 'label': 'Разделы'},
    ]


# ---------------------------------------------------------------------------
# Query parser & scoring
# ---------------------------------------------------------------------------

@dataclass
class ParsedQuery:
    raw: str
    normalized: str
    tokens: list[str] = field(default_factory=list)
    hash_ids: list[int] = field(default_factory=list)
    exam_numbers: list[int] = field(default_factory=list)
    dates: list[tuple[int, int, int | None]] = field(default_factory=list)


def parse_query(raw: str) -> ParsedQuery:
    text = str(raw or '').strip()
    pq = ParsedQuery(raw=text, normalized=text.lower())
    if not text:
        return pq
    working = text
    for m in _HASH_ID_RE.finditer(working):
        pq.hash_ids.append(int(m.group(1)))
    working = _HASH_ID_RE.sub(' ', working)

    for m in _NUM_RE.finditer(working):
        val = m.group(1) or m.group(2)
        if val:
            pq.exam_numbers.append(int(val))
    working = _NUM_RE.sub(' ', working)

    for m in _ISO_DATE_RE.finditer(working):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            pq.dates.append((mo, d, y))
    working = _ISO_DATE_RE.sub(' ', working)

    for m in _RU_DATE_RE.finditer(working):
        d, mo = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else None
        if y is not None and y < 100:
            y += 2000
        if 1 <= mo <= 12 and 1 <= d <= 31:
            pq.dates.append((mo, d, y))
    working = _RU_DATE_RE.sub(' ', working)

    seen: set[str] = set()
    for part in re.split(r'[\s,;:/\\|()\[\]{}"\']+', working.lower()):
        tok = part.strip('.-_')
        if tok and tok not in seen:
            seen.add(tok)
            pq.tokens.append(tok)
            if tok.isdigit() and 0 <= int(tok) <= 30 and len(pq.tokens) > 1:
                pq.exam_numbers.append(int(tok))
    return pq


def _score_text_match(
    pq: ParsedQuery,
    *,
    entity_num_id: int | None = None,
    exam_number: int | None = None,
    date_tuple: tuple[int, int, int | None] | None = None,
    title: str = '',
    meta: str = '',
    body: str = '',
    allow_partial_when_structured: bool = True,
) -> int:
    if not pq.raw:
        return 50
    score = 0
    t_low = (title or '').lower()
    m_low = (meta or '').lower()
    b_low = (body or '').lower()
    hay = f'{t_low} {m_low} {b_low}'

    if pq.hash_ids:
        if entity_num_id is not None and entity_num_id in pq.hash_ids:
            score += 120
        elif not any(f'#{hid}' in hay or str(hid) in hay for hid in pq.hash_ids):
            return 0

    if pq.dates:
        matched_date = False
        for mo, d, y in pq.dates:
            ddmm = f'{d:02d}.{mo:02d}'
            iso_md = f'{mo:02d}-{d:02d}'
            if date_tuple is not None and date_tuple[0] == mo and date_tuple[1] == d:
                if y is None or date_tuple[2] is None or date_tuple[2] == y:
                    matched_date = True
                    score += 85
                    break
            if ddmm in hay or iso_md in hay:
                matched_date = True
                score += 65
                break
        if not matched_date:
            return 0

    if pq.exam_numbers and exam_number is not None and exam_number in pq.exam_numbers:
        score += 90

    if pq.exam_numbers and not pq.tokens and not pq.hash_ids and not pq.dates:
        if exam_number is not None and exam_number in pq.exam_numbers:
            return score + 50
        if any(f'№{n}' in hay or f'№ {n}' in hay or f'задание {n}' in hay for n in pq.exam_numbers):
            return score + 40
        return 0

    if pq.tokens:
        for tok in pq.tokens:
            if tok.isdigit() and exam_number is not None and int(tok) == exam_number:
                score += 45
                continue
            if tok.isdigit() and entity_num_id is not None and int(tok) == entity_num_id:
                score += 100
                continue
            if tok in t_low:
                score += 80 if t_low.startswith(tok) else 60
            elif tok in m_low:
                score += 40
            elif tok in b_low:
                score += 20
            else:
                return 0
    elif not allow_partial_when_structured and score == 0:
        return 0

    return max(score, 10) if score > 0 else 0


# ---------------------------------------------------------------------------
# Item builders (rich human-readable metadata!)
# ---------------------------------------------------------------------------

def _item(
    *,
    entity_type: str,
    entity_id: str,
    category: str,
    title: str,
    subtitle: str,
    url: str,
    icon: str,
    badge: str = '',
    badge_tone: str = 'slate',
    preview: str = '',
    score: int = 10,
    drillable: bool = False,
    drill_label: str = '',
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    d: dict[str, Any] = {
        'type': entity_type,
        'id': str(entity_id),
        'category': category,
        'title': title,
        'subtitle': subtitle,
        'preview': preview,
        'url': url,
        'icon': icon,
        'badge': badge,
        'badge_tone': badge_tone,
        'score': int(score),
        'drillable': bool(drillable),
        'drill_label': drill_label or ('Внутрь' if drillable else ''),
    }
    if extra:
        d.update(extra)
    return d


def _page_item(p: dict[str, Any], score: int = 100) -> dict[str, Any]:
    browse_cat = _PAGE_TO_BROWSE_CATEGORY.get(p['id'])
    return _item(
        entity_type='page',
        entity_id=p['id'],
        category='pages',
        title=p['title'],
        subtitle=p['subtitle'],
        url=p['url'],
        icon=p['icon'],
        badge='Раздел',
        badge_tone='slate',
        score=score,
        extra={'browse_category': browse_cat} if browse_cat else None,
    )


def _lesson_item(l_obj: Lesson, tz_name: str, *, is_teacher: bool, score: int = 50) -> dict[str, Any]:
    st_name = (l_obj.student.name if l_obj.student else '') or ''
    d_str = _fmt_local_dt(l_obj.lesson_date, tz_name, '%d.%m.%Y %H:%M')
    dur_str = f'{int(l_obj.duration)} мин' if getattr(l_obj, 'duration', None) else ''
    subj = (getattr(l_obj, 'subject', None) or '').strip()
    status_lbl, status_tone = _lesson_status_meta(l_obj)
    meta_line = ' · '.join(x for x in [d_str, st_name, dur_str, subj] if x)
    preview = _extract_lesson_outcome_preview(l_obj)
    return _item(
        entity_type='lesson',
        entity_id=str(l_obj.lesson_id),
        category='lessons',
        title=l_obj.topic or 'Занятие по расписанию',
        subtitle=meta_line or status_lbl,
        preview=preview,
        url=f'/lesson/{l_obj.lesson_id}/room',
        icon='ph-video-camera',
        badge=status_lbl,
        badge_tone=status_tone,
        score=score,
        extra={
            'student_name': st_name,
            'student_id': l_obj.student_id,
            'topic': l_obj.topic,
            'date': d_str or None,
            'duration': getattr(l_obj, 'duration', None),
            'status': l_obj.status,
            'is_qa': is_lesson_qa(l_obj),
            'analytics_url': f'/teacher/analytics?mode=custom&student_ids={l_obj.student_id}&tab=lessons&open_lesson={l_obj.lesson_id}' if (is_teacher and l_obj.student_id) else None,
        },
    )


def _lesson_as_utc(dt: datetime | None) -> datetime | None:
    if not dt:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _filter_and_sort_lessons(rows: list[Lesson], lesson_status: str) -> list[Lesson]:
    ls = str(lesson_status or 'recent').strip().lower()
    now_utc = datetime.now(timezone.utc)
    week_ahead = now_utc + timedelta(days=7)

    if ls == 'completed':
        filtered = [l for l in rows if str(l.status or '').lower() == 'completed']
        filtered.sort(key=lambda l: (_lesson_as_utc(l.lesson_date) or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
        return filtered
    if ls == 'planned':
        filtered = [l for l in rows if str(l.status or '').lower() == 'planned' and not getattr(l, 'is_rescheduled', False)]
        filtered.sort(key=lambda l: (_lesson_as_utc(l.lesson_date) or datetime.max.replace(tzinfo=timezone.utc)))
        return filtered
    if ls == 'rescheduled_cancelled':
        filtered = [
            l for l in rows
            if str(l.status or '').lower() in ('cancelled', 'missed', 'rescheduled') or getattr(l, 'is_rescheduled', False)
        ]
        filtered.sort(key=lambda l: (_lesson_as_utc(l.lesson_date) or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
        return filtered
    if ls == 'all':
        out = list(rows)
        out.sort(key=lambda l: (_lesson_as_utc(l.lesson_date) or datetime.min.replace(tzinfo=timezone.utc)), reverse=True)
        return out

    # Default 'recent': up to 3 upcoming within next 7 days -> completed/in-progress/past DESC -> distant future ASC
    upcoming_soon: list[Lesson] = []
    past_or_done: list[Lesson] = []
    distant_future: list[Lesson] = []
    for l in rows:
        st = str(l.status or '').lower()
        dt = _lesson_as_utc(l.lesson_date)
        if st in ('planned',) and dt and now_utc <= dt <= week_ahead:
            upcoming_soon.append(l)
        elif st in ('planned',) and dt and dt > week_ahead:
            distant_future.append(l)
        else:
            past_or_done.append(l)
    upcoming_soon.sort(key=lambda l: _lesson_as_utc(l.lesson_date) or week_ahead)
    past_or_done.sort(key=lambda l: _lesson_as_utc(l.lesson_date) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    distant_future.sort(key=lambda l: _lesson_as_utc(l.lesson_date) or datetime.max.replace(tzinfo=timezone.utc))
    return upcoming_soon[:3] + past_or_done + upcoming_soon[3:] + distant_future


def _assignment_summary_badge(a_obj: Assignment, subs: list[Submission], now_utc: datetime) -> tuple[str, str, str]:
    """Return (status_label, badge_tone, filter_bucket)."""
    dl_utc = _lesson_as_utc(a_obj.deadline)
    statuses = [str(s.status or '').upper() for s in subs]
    if not statuses:
        if dl_utc and dl_utc < now_utc:
            return 'Просрочено', 'rose', 'overdue'
        return 'Выдано', 'slate', 'active'
    if any(st in ('SUBMITTED', 'NEEDS_MANUAL_REVIEW') for st in statuses):
        return 'На проверке', 'amber', 'active'
    if all(st == 'GRADED' for st in statuses):
        pcts = []
        for s in subs:
            if s.percentage is not None:
                pcts.append(float(s.percentage))
            elif s.total_score is not None and s.max_score:
                pcts.append(float(s.total_score) * 100.0 / float(s.max_score))
        if pcts:
            return f'Проверено · {round(sum(pcts) / len(pcts))}%', 'emerald', 'graded'
        return 'Проверено', 'emerald', 'graded'
    if dl_utc and dl_utc < now_utc and any(st in ('ASSIGNED', 'IN_PROGRESS', 'RETURNED') for st in statuses):
        return 'Просрочено', 'rose', 'overdue'
    if any(st == 'RETURNED' for st in statuses):
        return 'На доработке', 'sky', 'active'
    if any(st == 'IN_PROGRESS' for st in statuses):
        return 'В процессе', 'indigo', 'active'
    return 'Не сдано', 'slate', 'active'


def _assignment_item(
    a_obj: Assignment,
    tz_name: str,
    *,
    is_teacher: bool,
    pks: list[int] | None,
    now_utc: datetime,
    score: int = 50,
) -> tuple[dict[str, Any], str]:
    subs = [
        s for s in (a_obj.submissions or [])
        if str(s.status or '').upper() != 'REVOKED'
        and s.student and s.student.is_active
        and (pks is None or s.student_id in pks)
    ]
    st_names = sorted({s.student.name for s in subs if s.student and s.student.name})
    type_lbl = _assignment_type_label(a_obj.assignment_type)
    issued_str = _fmt_local_date(a_obj.created_at, tz_name)
    dl_str = _fmt_local_date(a_obj.deadline, tz_name)
    dl_part = f'Дедлайн {dl_str}' if dl_str else 'Без дедлайна'

    at_rows = list(a_obj.tasks or [])
    nums = sorted({int(at.task.task_number) for at in at_rows if at.task and at.task.task_number and at.task.task_number > 0})
    tasks_part = f'{len(at_rows)} зад.' + (f' ({", ".join(f"№{n}" for n in nums[:4])}{"…" if len(nums) > 4 else ""})' if nums else '')

    status_lbl, status_tone, bucket = _assignment_summary_badge(a_obj, subs, now_utc)
    preferred_sub = subs[0] if (not is_teacher and subs) else None
    url = f'/submissions/{preferred_sub.submission_id}' if preferred_sub else f'/assignments/{a_obj.assignment_id}'

    meta_parts = []
    if st_names:
        meta_parts.append(', '.join(st_names[:2]) + (f' +{len(st_names) - 2}' if len(st_names) > 2 else ''))
    if issued_str:
        meta_parts.append(f'Выдано {issued_str}')
    meta_parts.append(dl_part)

    preview = f'{type_lbl} · {tasks_part}'
    item = _item(
        entity_type='assignment',
        entity_id=str(a_obj.assignment_id),
        category='assignments',
        title=a_obj.title or f'Работа #{a_obj.assignment_id}',
        subtitle=' · '.join(meta_parts),
        preview=preview,
        url=url,
        icon='ph-clipboard-text',
        badge=status_lbl,
        badge_tone=status_tone,
        score=score,
        drillable=True,
        drill_label='Задачи',
        extra={
            'description': a_obj.description or '',
            'assignment_type': type_lbl,
            'issued_date': issued_str or None,
            'deadline': dl_str or None,
            'tasks_count': len(at_rows),
            'status_bucket': bucket,
        },
    )
    return item, bucket


def _resolve_student_course(st: Student, courses: list[Course]) -> tuple[str, str]:
    cat_low = (st.category or '').lower()
    for cr in courses:
        tl = (cr.title or '').lower()
        if ('огэ' in cat_low and 'огэ' in tl) or ('егэ' in cat_low and 'егэ' in tl):
            return f'ec:{cr.id}', cr.title
    if courses:
        return f'ec:{courses[0].id}', courses[0].title
    return 'all', (st.category or 'Общий курс')


def _compute_matrix_items_for_student(
    st: Student,
    courses: list[Course],
    tz_name: str,
    *,
    limit: int = 8,
    filter_nums: list[int] | None = None,
    base_score: int = 75,
) -> list[dict[str, Any]]:
    sid = int(st.student_id)
    def_ckey, def_clabel = _resolve_student_course(st, courses)

    # Aggregate real Answer accuracy per task_number for this student
    ans_rows = (
        db.session.query(Tasks.task_number, Answer.is_correct, Answer.updated_at, Tasks.course_id)
        .join(AssignmentTask, AssignmentTask.task_id == Tasks.task_id)
        .join(Answer, Answer.assignment_task_id == AssignmentTask.assignment_task_id)
        .join(Submission, Submission.submission_id == Answer.submission_id)
        .filter(
            Submission.student_id == sid,
            Submission.status != 'REVOKED',
            Tasks.task_number.isnot(None),
        )
        .all()
    )
    stats: dict[int, dict[str, Any]] = {}
    course_by_id = {cr.id: cr.title for cr in courses}
    for t_num, is_ok, upd_at, c_id in ans_rows:
        n = int(t_num)
        if filter_nums and n not in filter_nums:
            continue
        rec = stats.setdefault(n, {'total': 0, 'ok': 0, 'last': None, 'course_id': c_id})
        if is_ok is not None:
            rec['total'] += 1
            if is_ok:
                rec['ok'] += 1
        if upd_at and (rec['last'] is None or upd_at > rec['last']):
            rec['last'] = upd_at
        if c_id and not rec['course_id']:
            rec['course_id'] = c_id

    if not stats and filter_nums:
        for n in filter_nums:
            stats[int(n)] = {'total': 0, 'ok': 0, 'last': None, 'course_id': None}
    elif not stats:
        # Fallback to numbers present in student's assigned tasks
        seen = (
            db.session.query(Tasks.task_number)
            .join(AssignmentTask, AssignmentTask.task_id == Tasks.task_id)
            .join(Submission, Submission.assignment_id == AssignmentTask.assignment_id)
            .filter(Submission.student_id == sid, Tasks.task_number >= 0, Tasks.task_number <= 30)
            .distinct()
            .order_by(Tasks.task_number.asc())
            .limit(limit)
            .all()
        )
        for (n,) in seen:
            if n is not None:
                stats[int(n)] = {'total': 0, 'ok': 0, 'last': None, 'course_id': None}

    out: list[dict[str, Any]] = []
    # Sort lowest accuracy first or numeric ascending
    for n in sorted(stats.keys())[:limit]:
        rec = stats[n]
        c_title = course_by_id.get(rec['course_id']) or def_clabel
        c_key = f'ec:{rec["course_id"]}' if rec['course_id'] in course_by_id else def_ckey
        num_lbl = 'Авторское' if n == 0 else f'№{n}'
        title = f'{st.name} · {num_lbl} ({c_title})'
        if rec['total'] > 0:
            pct = round(rec['ok'] * 100.0 / rec['total'])
            if pct >= 80:
                lv, tone = 'Сильно', 'emerald'
            elif pct >= 55:
                lv, tone = 'В процессе', 'amber'
            else:
                lv, tone = 'Проблема', 'rose'
            last_str = _fmt_local_date(rec['last'], tz_name)
            sub = f'Верно {rec["ok"]} из {rec["total"]} ({pct}%) · {lv}' + (f' · посл. {last_str}' if last_str else '')
            badge = f'{num_lbl} · {pct}%'
        else:
            tone = 'slate'
            sub = f'{c_title} · Пока нет проверенных попыток'
            badge = num_lbl
        out.append(_item(
            entity_type='analytics_matrix',
            entity_id=f'{sid}:{c_key}:{n}',
            category='analytics',
            title=title,
            subtitle=sub,
            url=f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix&open_matrix={c_key}:{n}',
            icon='ph-hash',
            badge=badge,
            badge_tone=tone,
            score=base_score,
        ))
    return out


def _task_item(t_obj: Tasks, *, is_teacher: bool, score: int = 50) -> dict[str, Any]:
    num = int(t_obj.task_number or 0)
    num_lbl = 'Авторское' if num == 0 else f'№{num}'
    c_title = t_obj.course.title if t_obj.course else (t_obj.source_name or 'Банк задач')
    title = f'Задача #{t_obj.task_id} · {num_lbl} · {c_title}'
    snippet = _clean_math_snippet(t_obj.content_html, 130) or 'Условие в банке задач'
    preview = ''
    if is_teacher and t_obj.answer:
        ans = _clean_math_snippet(t_obj.answer, 40)
        if ans:
            preview = f'Ответ: {ans}'
    return _item(
        entity_type='task',
        entity_id=str(t_obj.task_id),
        category='tasks',
        title=title,
        subtitle=snippet,
        preview=preview,
        url=f'/task-generator/bank/{t_obj.task_id}',
        icon='ph-file-code',
        badge=num_lbl,
        badge_tone='indigo',
        score=score,
        extra={
            'site_task_id': t_obj.site_task_id,
            'task_number': t_obj.task_number,
            'course_id': t_obj.course_id,
            'course_title': c_title,
            'content_preview': snippet,
        },
    )


# ---------------------------------------------------------------------------
# Drill-down handlers
# ---------------------------------------------------------------------------

def _drill_assignment(user: User, assignment_id_str: str, pq: ParsedQuery) -> dict[str, Any]:
    if not str(assignment_id_str).isdigit():
        return {'success': False, 'error': 'Некорректный ID работы', 'items': [], 'breadcrumb': None}
    assignment = can_access_assignment_record(user, int(assignment_id_str))
    if not assignment:
        return {'success': False, 'error': 'Нет доступа к работе', 'items': [], 'breadcrumb': None}

    is_teacher = is_teacher_like(user)
    pks = get_scoped_student_pks(user)
    sub_query = Submission.query.filter(Submission.assignment_id == assignment.assignment_id, Submission.status != 'REVOKED')
    if pks is not None and not is_teacher:
        sub_query = sub_query.filter(Submission.student_id.in_(pks)) if pks else sub_query.filter(False)
    preferred_sub = sub_query.order_by(Submission.submission_id.asc()).first()

    at_rows = (
        AssignmentTask.query.options(joinedload(AssignmentTask.task).joinedload(Tasks.course))
        .filter(AssignmentTask.assignment_id == assignment.assignment_id)
        .order_by(AssignmentTask.order_index.asc(), AssignmentTask.assignment_task_id.asc())
        .all()
    )

    items: list[dict[str, Any]] = []
    if not pq.tokens and not pq.hash_ids and not pq.exam_numbers:
        open_url = (
            f'/assignments/{assignment.assignment_id}'
            if is_teacher
            else (f'/submissions/{preferred_sub.submission_id}' if preferred_sub else f'/assignments/{assignment.assignment_id}')
        )
        items.append(_item(
            entity_type='assignment',
            entity_id=str(assignment.assignment_id),
            category='assignments',
            title=f'Открыть всю работу: {assignment.title}',
            subtitle=f'{_assignment_type_label(assignment.assignment_type)} · задач: {len(at_rows)}',
            url=open_url,
            icon='ph-clipboard-text',
            badge='Работа',
            badge_tone='indigo',
            score=110,
        ))

    for idx, at in enumerate(at_rows, start=1):
        t = at.task
        t_num = t.task_number if t else None
        t_id = at.task_id
        num_lbl = f'№{t_num}' if t_num else ('Авторское' if t_num == 0 else f'#{idx}')
        preview = _clean_math_snippet(t.content_html if t else '', 120)
        c_title = t.course.title if (t and t.course) else ''
        title = f'Задание {idx} · {num_lbl}' + (f' · {c_title}' if c_title else '') + (f' (#{t_id})' if t_id else '')
        url = (
            f'/task-workspace/?context_type=submission_task&context_id={preferred_sub.submission_id}&assignment_task_id={at.assignment_task_id}'
            if preferred_sub
            else f'/assignments/{assignment.assignment_id}?task={at.assignment_task_id}'
        )
        score = 60
        if pq.raw:
            score = _score_text_match(pq, entity_num_id=int(t_id) if t_id else None, exam_number=int(t_num) if t_num is not None else None, title=title, meta=f'{assignment.title} {num_lbl}', body=preview)
            if score <= 0:
                continue
        items.append(_item(
            entity_type='assignment_task',
            entity_id=f'{assignment.assignment_id}:{at.assignment_task_id}',
            category='assignments',
            title=title,
            subtitle=preview or assignment.title,
            url=url,
            icon='ph-file-text',
            badge=num_lbl,
            badge_tone='amber',
            score=score,
        ))

    return {
        'success': True,
        'breadcrumb': {
            'type': 'assignment',
            'id': str(assignment.assignment_id),
            'title': assignment.title,
            'subtitle': f'{_assignment_type_label(assignment.assignment_type)} · {len(at_rows)} зад.',
        },
        'items': items,
        'total': len(items),
        'has_more': False,
        'next_offset': len(items),
    }


def _drill_student(user: User, student_id_str: str, pq: ParsedQuery) -> dict[str, Any]:
    if not str(student_id_str).isdigit():
        return {'success': False, 'error': 'Некорректный ID ученика', 'items': [], 'breadcrumb': None}
    student = can_access_student_record(user, int(student_id_str))
    if not student:
        return {'success': False, 'error': 'Нет доступа к ученику', 'items': [], 'breadcrumb': None}

    tz_name = _viewer_tz_name(user)
    is_teacher = is_teacher_like(user)
    sid = int(student.student_id)
    now_utc = datetime.now(timezone.utc)
    pks = get_scoped_student_pks(user)
    items: list[dict[str, Any]] = []

    if is_teacher:
        quick_links = [
            ('analytics_tab', f'{sid}:overview', f'{student.name} · Аналитика 360°', 'Общая сводка, KPI, динамика', f'/teacher/analytics?mode=custom&student_ids={sid}', 'ph-chart-line-up', 'Аналитика', 'indigo'),
            ('analytics_tab', f'{sid}:dossier', f'{student.name} · Досье и заметки', 'Личные заметки, комментарии семье, точки', f'/teacher/analytics?mode=custom&student_ids={sid}&tab=dossier', 'ph-notebook', 'Досье', 'violet'),
            ('analytics_tab', f'{sid}:matrix', f'{student.name} · Матрица экзамена', 'Успешность по каждому номеру', f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix', 'ph-grid-four', 'Матрица', 'indigo'),
            ('analytics_tab', f'{sid}:lessons', f'{student.name} · История уроков', 'Посещаемость и итоги занятий', f'/teacher/analytics?mode=custom&student_ids={sid}&tab=lessons', 'ph-calendar-check', 'Уроки', 'emerald'),
            ('student', str(sid), f'{student.name} · Карточка ученика', student.category or 'Профиль ученика', f'/teacher/students/{sid}', 'ph-user', 'Профиль', 'slate'),
        ]
    else:
        quick_links = [('student', str(sid), f'{student.name} · Аналитика', 'Статистика и прогресс', f'/student/{sid}/analytics', 'ph-chart-line-up', 'Аналитика', 'indigo')]

    for etype, eid, title, subtitle, url, icon, badge, tone in quick_links:
        sc = _score_text_match(pq, entity_num_id=sid, title=title, meta=badge, body=subtitle) if pq.raw else 95
        if sc > 0:
            items.append(_item(entity_type=etype, entity_id=eid, category='analytics', title=title, subtitle=subtitle, url=url, icon=icon, badge=badge, badge_tone=tone, score=sc))

    lq = apply_active_lesson_user_filter(apply_lesson_qa_filter(Lesson.query.options(joinedload(Lesson.student)).filter(Lesson.student_id == sid), actor=user))
    if not is_admin_viewer(user) and _get_effective_role(user) == 'tutor':
        lq = lq.filter(Lesson.teacher_id == int(user.id))
    for l_obj in _filter_and_sort_lessons(lq.limit(40).all(), 'recent')[:6]:
        it = _lesson_item(l_obj, tz_name, is_teacher=is_teacher, score=72)
        if pq.raw:
            d_local = to_viewer_tz(l_obj.lesson_date, tz_name) if l_obj.lesson_date else None
            d_tuple = (d_local.month, d_local.day, d_local.year) if d_local else None
            sc = _score_text_match(pq, entity_num_id=l_obj.lesson_id, date_tuple=d_tuple, title=it['title'], meta=it['subtitle'], body=it['preview'])
            if sc <= 0:
                continue
            it['score'] = sc
        items.append(it)

    if is_teacher:
        courses = Course.query.filter(Course.is_active.is_(True)).order_by(Course.id.asc()).all()
        for mi in _compute_matrix_items_for_student(student, courses, tz_name, limit=12, filter_nums=pq.exam_numbers or None, base_score=60):
            if pq.raw:
                sc = _score_text_match(pq, title=mi['title'], meta=f'матрица {mi["badge"]} {mi["subtitle"]}')
                if sc <= 0:
                    continue
                mi['score'] = sc
            items.append(mi)

    aq = apply_assignment_qa_filter(
        Assignment.query.options(
            joinedload(Assignment.submissions).joinedload(Submission.student),
            joinedload(Assignment.tasks).joinedload(AssignmentTask.task),
        ).filter(exists().where(and_(Submission.assignment_id == Assignment.assignment_id, Submission.student_id == sid, Submission.status != 'REVOKED'))),
        actor=user,
    )
    if not is_admin_viewer(user) and _get_effective_role(user) == 'tutor':
        aq = aq.filter(Assignment.created_by_id == int(user.id))
    for a_obj in aq.order_by(Assignment.created_at.desc(), Assignment.assignment_id.desc()).limit(5).all():
        it, _ = _assignment_item(a_obj, tz_name, is_teacher=is_teacher, pks=pks, now_utc=now_utc, score=52)
        if pq.raw:
            sc = _score_text_match(pq, entity_num_id=a_obj.assignment_id, title=it['title'], meta=it['subtitle'], body=it['preview'])
            if sc <= 0:
                continue
            it['score'] = sc
        items.append(it)

    items.sort(key=lambda x: (-x['score'], x['title'].lower()))
    return {
        'success': True,
        'breadcrumb': {'type': 'student', 'id': str(sid), 'title': student.name, 'subtitle': student.category or 'Ученик'},
        'items': items,
        'total': len(items),
        'has_more': False,
        'next_offset': len(items),
    }


# ---------------------------------------------------------------------------
# Main universal search (with QA mode, rich metadata, subfilters & pagination)
# ---------------------------------------------------------------------------

def _paginate(items: list[dict[str, Any]], offset: int, limit: int) -> tuple[list[dict[str, Any]], int, bool, int]:
    total = len(items)
    off = max(0, int(offset or 0))
    lim = max(1, min(50, int(limit or 20)))
    page_items = items[off: off + lim]
    next_off = off + len(page_items)
    has_more = next_off < total
    return page_items, total, has_more, next_off


def _build_filter_facets(user: User, pks: list[int] | None) -> dict[str, Any]:
    facets: dict[str, Any] = {'students': [], 'courses': []}
    if is_teacher_like(user):
        facets['courses'] = [
            {'id': c.id, 'title': c.title}
            for c in Course.query.filter(Course.is_active.is_(True)).order_by(Course.title.asc()).limit(25).all()
        ]
        if pks is None or pks:
            sq = _active_student_query(user, exclude_staff=True)
            if pks is not None:
                sq = sq.filter(Student.student_id.in_(pks))
            facets['students'] = [
                {'id': s.student_id, 'name': s.name}
                for s in sq.order_by(Student.name.asc()).limit(80).all()
                if s.name
            ]
    return facets


def universal_search(
    user: User | None,
    query: str = '',
    *,
    category: str = 'all',
    mode: str = 'navigate',
    context_student_id: int | None = None,
    context_lesson_id: int | None = None,
    lesson_status: str = 'recent',
    assignment_status: str = 'all',
    task_course_id: int | None = None,
    task_number: int | None = None,
    drill_type: str = '',
    drill_id: str = '',
    offset: int = 0,
    limit: int = 20,
    limit_per_group: int = 8,
    total_limit: int = 60,
) -> dict[str, Any]:
    if not user or not getattr(user, 'is_active', False):
        return {'success': False, 'error': 'Требуется авторизация', 'items': [], 'groups': {}, 'total': 0, 'has_more': False, 'next_offset': 0}

    norm_mode = 'insert_link' if str(mode or '').strip().lower() in ('insert_link', 'picker') else 'navigate'
    cat = str(category or 'all').strip().lower() or 'all'
    available_cats = get_available_categories(user)
    allowed_cat_keys = {c['key'] for c in available_cats}
    if cat not in allowed_cat_keys:
        cat = 'all'

    qa_mode = get_qa_visibility_mode(user)
    tz_name = _viewer_tz_name(user)
    now_utc = datetime.now(timezone.utc)
    off = max(0, int(offset or 0))
    lim = max(1, min(50, int(limit or 20)))

    ctx_lesson = can_access_lesson_record(user, int(context_lesson_id)) if context_lesson_id else None
    ctx_student = can_access_student_record(user, int(context_student_id)) if context_student_id else None
    if not ctx_student and ctx_lesson and ctx_lesson.student_id:
        ctx_student = can_access_student_record(user, int(ctx_lesson.student_id))
    ctx_sid = int(ctx_student.student_id) if ctx_student else None
    ctx_lid = int(ctx_lesson.lesson_id) if ctx_lesson else None

    pq = parse_query(query)
    if drill_type and drill_id:
        dt = drill_type.strip().lower()
        res = _drill_assignment(user, drill_id, pq) if dt == 'assignment' else (
            _drill_student(user, drill_id, pq) if dt == 'student'
            else {'success': False, 'error': 'Неизвестный тип перехода', 'items': [], 'breadcrumb': None}
        )
        res.update({'categories': available_cats, 'query': pq.raw, 'mode': norm_mode, 'drill_type': dt, 'drill_id': str(drill_id), 'qa_mode': qa_mode})
        return res

    role = _get_effective_role(user)
    is_admin = is_admin_viewer(user)
    is_teacher = is_teacher_like(user)
    pks = get_scoped_student_pks(user)  # None = all active QA-filtered students
    facets = _build_filter_facets(user, pks) if off == 0 else None
    active_courses = Course.query.filter(Course.is_active.is_(True)).order_by(Course.id.asc()).all()

    def _finish(items: list[dict[str, Any]], *, is_empty: bool, already_ordered: bool = False) -> dict[str, Any]:
        if not already_ordered:
            items.sort(key=lambda x: (-x['score'], x['title'].lower()))
        page_items, total, has_more, next_off = _paginate(items, off, lim)
        groups: dict[str, list[dict[str, Any]]] = {}
        for it in page_items:
            groups.setdefault(it['category'], []).append(it)
        resp: dict[str, Any] = {
            'success': True,
            'query': pq.raw,
            'category': cat,
            'mode': norm_mode,
            'qa_mode': qa_mode,
            'timezone': tz_name,
            'context_student_id': ctx_sid,
            'context_student_name': ctx_student.name if ctx_student else None,
            'categories': available_cats,
            'items': page_items,
            'groups': groups,
            'total': total,
            'offset': off,
            'limit': lim,
            'has_more': has_more,
            'next_offset': next_off,
            'is_empty_query': is_empty,
        }
        if facets is not None:
            resp['facets'] = facets
        return resp

    # Fast path: Ctrl+K navigate mode with empty query & category=all
    if not pq.raw and cat == 'all' and norm_mode == 'navigate':
        pages = [_page_item(p, 100 - i) for i, p in enumerate(get_role_pages(user)[:12])]
        return _finish(pages, is_empty=True, already_ordered=True)

    want = (lambda k: True) if cat == 'all' else (lambda k: cat == k)
    is_single_cat = (cat != 'all')
    cap_per_group = 500 if is_single_cat else limit_per_group
    all_items: list[dict[str, Any]] = []
    preserve_order = False

    # 1. Pages (skip in empty-query insert_link mode!)
    if want('pages') and (pq.raw or cat == 'pages'):
        page_hits: list[dict[str, Any]] = []
        for idx, p in enumerate(get_role_pages(user)):
            if not pq.raw:
                page_hits.append(_page_item(p, 100 - idx))
            else:
                sc = _score_text_match(pq, title=p['title'], meta=p['keywords'], body=p['subtitle'], allow_partial_when_structured=False)
                if sc > 0:
                    page_hits.append(_page_item(p, sc))
        page_hits.sort(key=lambda x: -x['score'])
        all_items.extend(page_hits[:cap_per_group])
        if is_single_cat:
            preserve_order = True

    # 2. Students & Groups (NEVER include creator/admin/tutor accounts!)
    visible_students_for_hints: list[Student] = []
    matched_students: list[Student] = []
    if pks is None or pks:
        sq_base = _active_student_query(user, exclude_staff=True)
        if pks is not None:
            sq_base = sq_base.filter(Student.student_id.in_(pks))
        visible_students_for_hints = sq_base.order_by(Student.name.asc()).limit(150).all()

    for st in visible_students_for_hints:
        if not pq.raw:
            matched_students.append(st)
        else:
            sc = _score_text_match(pq, entity_num_id=int(st.student_id), title=st.name or '', meta=f'{st.category or ""} {st.platform_id or ""}')
            if sc > 0 or (pq.tokens and any(tok in (st.name or '').lower() for tok in pq.tokens if not tok.isdigit() and len(tok) >= 2)):
                matched_students.append(st)

    if want('students') and role != 'student' and (cat == 'students' or pq.raw or (norm_mode == 'insert_link' and not ctx_student)):
        st_hits: list[dict[str, Any]] = []
        for st in visible_students_for_hints:
            sc = _score_text_match(pq, entity_num_id=int(st.student_id), title=st.name or '', meta=f'{st.category or ""} {st.platform_id or ""}') if pq.raw else (106 if (ctx_sid and st.student_id == ctx_sid) else 70)
            if sc > 0:
                url = f'/teacher/students/{st.student_id}' if is_teacher else f'/student/{st.student_id}/analytics'
                st_hits.append(_item(
                    entity_type='student',
                    entity_id=str(st.student_id),
                    category='students',
                    title=st.name or f'Ученик #{st.student_id}',
                    subtitle=f'{st.category or "Профиль ученика"}' + (f' · #{st.platform_id}' if st.platform_id else ''),
                    url=url,
                    icon='ph-user',
                    badge='Ученик',
                    badge_tone='indigo',
                    score=sc + 10,
                    drillable=True,
                    drill_label='Внутрь',
                    extra={'name': st.name, 'platform_id': st.platform_id, 'is_active': st.is_active, 'is_qa': is_student_qa(st)},
                ))
        if is_teacher:
            gq = apply_group_qa_filter(SchoolGroup.query, actor=user)
            if not is_admin:
                gq = gq.filter(SchoolGroup.owner_user_id == int(user.id))
            for grp in gq.order_by(SchoolGroup.updated_at.desc()).limit(60).all():
                sc = _score_text_match(pq, entity_num_id=int(grp.group_id), title=grp.title or '', meta=f'{grp.subject or ""} {grp.tag or ""}', body=grp.description or '') if pq.raw else 65
                if sc > 0:
                    st_hits.append(_item(
                        entity_type='group',
                        entity_id=str(grp.group_id),
                        category='students',
                        title=grp.title,
                        subtitle=f'Группа · {grp.subject or grp.tag or "Состав"}',
                        url=f'/groups/{grp.group_id}',
                        icon='ph-users-three',
                        badge='Группа',
                        badge_tone='sky',
                        score=sc,
                    ))
        st_hits.sort(key=lambda x: (-x['score'], x['title'].lower()))
        all_items.extend(st_hits[:cap_per_group])

    # 3. Lessons (timezone-aware, rich metadata, smart sorting!)
    if want('lessons'):
        lq = apply_active_lesson_user_filter(
            apply_lesson_qa_filter(Lesson.query.options(joinedload(Lesson.student)), actor=user)
        )
        if not is_admin:
            if role == 'tutor':
                lq = lq.filter(Lesson.teacher_id == int(user.id))
            else:
                lq = lq.filter(Lesson.student_id.in_(pks)) if pks else lq.filter(False)
        if ctx_sid is not None:
            lq = lq.filter(Lesson.student_id == ctx_sid)

        raw_lessons: list[Lesson] = []
        if pq.hash_ids:
            raw_lessons.extend(lq.filter(Lesson.lesson_id.in_(pq.hash_ids)).all())
        existing_lids = {l.lesson_id for l in raw_lessons}
        for l_obj in lq.order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).limit(400).all():
            if l_obj.lesson_id not in existing_lids:
                raw_lessons.append(l_obj)

        sorted_lessons = _filter_and_sort_lessons(raw_lessons, lesson_status)
        l_hits: list[dict[str, Any]] = []
        for idx, l_obj in enumerate(sorted_lessons):
            it = _lesson_item(l_obj, tz_name, is_teacher=is_teacher, score=100 - min(idx, 90))
            if pq.raw:
                d_local = to_viewer_tz(l_obj.lesson_date, tz_name) if l_obj.lesson_date else None
                d_tuple = (d_local.month, d_local.day, d_local.year) if d_local else None
                sc = _score_text_match(
                    pq,
                    entity_num_id=l_obj.lesson_id,
                    date_tuple=d_tuple,
                    title=it['title'],
                    meta=f'{it["subtitle"]} {it["badge"]} урок занятие',
                    body=f'{it["preview"]} {l_obj.notes or ""} {l_obj.homework or ""}',
                )
                if sc <= 0:
                    continue
                it['score'] = sc
            elif ctx_lid and l_obj.lesson_id == ctx_lid:
                it['score'] = 150
            l_hits.append(it)
            if not is_single_cat and len(l_hits) >= (6 if not pq.raw else limit_per_group):
                break
        if is_single_cat and not pq.raw:
            preserve_order = True
            all_items.extend(l_hits)
        else:
            l_hits.sort(key=lambda x: -x['score'])
            all_items.extend(l_hits[:cap_per_group])

    # 4. Assignments (strict created_at DESC, human labels, issued/deadline/status!)
    if want('assignments'):
        aq = apply_assignment_qa_filter(
            Assignment.query.options(
                joinedload(Assignment.submissions).joinedload(Submission.student),
                joinedload(Assignment.tasks).joinedload(AssignmentTask.task),
            ),
            actor=user,
        )
        if not is_admin:
            if role == 'tutor':
                aq = aq.filter(Assignment.created_by_id == int(user.id))
            else:
                if pks:
                    aq = aq.filter(exists().where(and_(
                        Submission.assignment_id == Assignment.assignment_id,
                        Submission.student_id.in_(pks),
                        Submission.status != 'REVOKED',
                    )))
                else:
                    aq = aq.filter(False)
        if ctx_sid is not None:
            aq = aq.filter(exists().where(and_(
                Submission.assignment_id == Assignment.assignment_id,
                Submission.student_id == ctx_sid,
                Submission.status != 'REVOKED',
            )))

        raw_assigns: list[Assignment] = []
        if pq.hash_ids:
            raw_assigns.extend(aq.filter(Assignment.assignment_id.in_(pq.hash_ids)).all())
        existing_aids = {a.assignment_id for a in raw_assigns}
        for a_obj in aq.order_by(Assignment.created_at.desc(), Assignment.assignment_id.desc()).limit(300).all():
            if a_obj.assignment_id not in existing_aids:
                raw_assigns.append(a_obj)

        a_status_filter = str(assignment_status or 'all').strip().lower()
        a_hits: list[dict[str, Any]] = []
        for idx, a_obj in enumerate(raw_assigns):
            it, bucket = _assignment_item(a_obj, tz_name, is_teacher=is_teacher, pks=pks, now_utc=now_utc, score=95 - min(idx, 80))
            if a_status_filter != 'all' and bucket != a_status_filter:
                continue
            if pq.raw:
                dl_local = to_viewer_tz(a_obj.deadline, tz_name) if a_obj.deadline else None
                d_tuple = (dl_local.month, dl_local.day, dl_local.year) if dl_local else None
                sc = _score_text_match(
                    pq,
                    entity_num_id=a_obj.assignment_id,
                    date_tuple=d_tuple,
                    title=it['title'],
                    meta=f'{it["subtitle"]} {it["preview"]} {it["badge"]} работа дз',
                    body=a_obj.description or '',
                )
                if sc <= 0:
                    continue
                it['score'] = sc
            a_hits.append(it)
            if not is_single_cat and len(a_hits) >= (5 if not pq.raw else limit_per_group):
                break
        if is_single_cat and not pq.raw:
            preserve_order = True
            all_items.extend(a_hits)
        else:
            a_hits.sort(key=lambda x: -x['score'])
            all_items.extend(a_hits[:cap_per_group])

    # 5. Analytics (checkpoints + REAL course/accuracy matrix numbers!)
    if want('analytics'):
        a_hits: list[dict[str, Any]] = []
        if pks is None or pks:
            cpq = _filter_by_student_qa(
                StudentDiagnosticCheckpoint.query.options(
                    joinedload(StudentDiagnosticCheckpoint.student),
                    joinedload(StudentDiagnosticCheckpoint.course),
                ),
                StudentDiagnosticCheckpoint.student_id,
                user,
            )
            if pks is not None:
                cpq = cpq.filter(StudentDiagnosticCheckpoint.student_id.in_(pks))
            if ctx_sid is not None:
                cpq = cpq.filter(StudentDiagnosticCheckpoint.student_id == ctx_sid)
            if not is_admin and role == 'tutor':
                cpq = cpq.filter(or_(
                    StudentDiagnosticCheckpoint.created_by_user_id == int(user.id),
                    StudentDiagnosticCheckpoint.created_by_user_id.is_(None),
                ))
            for cp in cpq.order_by(StudentDiagnosticCheckpoint.created_at.desc()).limit(100).all():
                if not cp.student or not cp.student.is_active:
                    continue
                d_str = _fmt_local_date(cp.created_at, tz_name)
                score_txt = ''
                if cp.score_value is not None and cp.max_score is not None:
                    score_txt = f'{cp.score_value:g}/{cp.max_score:g}'
                elif cp.grade_text:
                    score_txt = cp.grade_text
                if cp.predicted_score is not None:
                    score_txt = f'{score_txt} · прогноз {cp.predicted_score}' if score_txt else f'прогноз {cp.predicted_score}'
                sub = ' · '.join(x for x in [cp.student.name, d_str, score_txt] if x)
                sc = 108
                if pq.raw:
                    d_local = to_viewer_tz(cp.created_at, tz_name) if cp.created_at else None
                    d_tuple = (d_local.month, d_local.day, d_local.year) if d_local else None
                    sc = _score_text_match(pq, entity_num_id=cp.checkpoint_id, date_tuple=d_tuple, title=cp.title or 'Контрольная точка', meta=f'{sub} контрольная точка диагностика', body=f'{cp.teacher_comment or ""} {cp.note or ""}')
                    if sc <= 0:
                        continue
                url = f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier' if is_teacher else f'/student/{cp.student_id}/diagnostics'
                a_hits.append(_item(
                    entity_type='checkpoint',
                    entity_id=str(cp.checkpoint_id),
                    category='analytics',
                    title=cp.title or 'Контрольная точка',
                    subtitle=sub,
                    preview=_strip_html(cp.teacher_comment or cp.note, 110),
                    url=url,
                    icon='ph-flag-checkered',
                    badge='Точка',
                    badge_tone='sky',
                    score=sc,
                ))

        if is_teacher:
            target_sts = [ctx_student] if ctx_student else (
                matched_students[:3] if (pq.raw and (pq.exam_numbers or any(w in pq.normalized for w in ('аналит', 'матриц', 'досье', 'посещ'))))
                else (visible_students_for_hints[:3] if (not pq.raw and (cat == 'analytics' or norm_mode == 'insert_link')) else [])
            )
            for st in target_sts:
                if not st:
                    continue
                if not pq.raw and cat == 'analytics':
                    _, def_clabel = _resolve_student_course(st, active_courses)
                    a_hits.append(_item(
                        entity_type='analytics_tab',
                        entity_id=f'{st.student_id}:matrix',
                        category='analytics',
                        title=f'{st.name} · Матрица экзамена',
                        subtitle=f'{def_clabel} · Все номера в Аналитике 360°',
                        url=f'/teacher/analytics?mode=custom&student_ids={st.student_id}&tab=matrix',
                        icon='ph-grid-four',
                        badge='Матрица',
                        badge_tone='indigo',
                        score=104 if (ctx_sid and st.student_id == ctx_sid) else 80,
                    ))
                filter_nums = pq.exam_numbers[:4] if (pq.raw and pq.exam_numbers) else None
                per_st = 20 if (ctx_sid and cat == 'analytics') else (4 if not pq.raw else 3)
                for mi in _compute_matrix_items_for_student(
                    st, active_courses, tz_name,
                    limit=per_st,
                    filter_nums=filter_nums,
                    base_score=105 if pq.raw else (102 if (ctx_sid and st.student_id == ctx_sid) else 76),
                ):
                    a_hits.append(mi)
        elif not is_teacher and ctx_student:
            a_hits.append(_item(
                entity_type='student',
                entity_id=str(ctx_student.student_id),
                category='analytics',
                title=f'{ctx_student.name} · Моя аналитика',
                subtitle='Статистика и прогресс по заданиям',
                url=f'/student/{ctx_student.student_id}/analytics',
                icon='ph-chart-line-up',
                badge='Аналитика',
                badge_tone='indigo',
                score=90,
            ))

        a_hits.sort(key=lambda x: (-x['score'], x['title'].lower()))
        all_items.extend(a_hits[:cap_per_group])

    # 6. Bank Tasks (clean math snippet, real course, course & number subfilters!)
    if want('tasks') and is_teacher and (cat == 'tasks' or pq.raw):
        tq = Tasks.query.options(joinedload(Tasks.course)).filter(
            Tasks.is_active.is_(True),
            Tasks.ingest_status != 'retired_2027',
        )
        if not is_admin:
            tq = tq.filter(or_(
                and_(
                    or_(Tasks.bank_origin.is_(None), Tasks.bank_origin != 'manual'),
                    or_(Tasks.site_task_id.is_(None), ~Tasks.site_task_id.like('manual:%')),
                ),
                Tasks.created_by_id == int(user.id),
            ))
        if task_course_id is not None:
            tq = tq.filter(Tasks.course_id == int(task_course_id))
        if task_number is not None:
            tq = tq.filter(Tasks.task_number == int(task_number))

        t_candidates: dict[int, Tasks] = {}
        if not pq.raw:
            for t_obj in tq.order_by(Tasks.task_id.desc()).limit(200).all():
                t_candidates[t_obj.task_id] = t_obj
        else:
            ids_to_lookup = list(pq.hash_ids)
            for tok in pq.tokens:
                if tok.isdigit() and len(tok) >= 2:
                    ids_to_lookup.append(int(tok))
            if ids_to_lookup:
                for t_obj in tq.filter(Tasks.task_id.in_(ids_to_lookup)).limit(20).all():
                    t_candidates[t_obj.task_id] = t_obj
                for t_obj in tq.filter(Tasks.site_task_id.in_([str(i) for i in ids_to_lookup])).limit(10).all():
                    t_candidates[t_obj.task_id] = t_obj
            if pq.exam_numbers and task_number is None:
                for t_obj in tq.filter(Tasks.task_number.in_(pq.exam_numbers)).limit(40).all():
                    t_candidates[t_obj.task_id] = t_obj
            text_tokens = [tok for tok in pq.tokens if not tok.isdigit() and len(tok) >= 2]
            if text_tokens:
                cond = and_(*[Tasks.content_html.ilike(f'%{tok}%') for tok in text_tokens[:4]])
                for t_obj in tq.filter(cond).limit(80).all():
                    t_candidates[t_obj.task_id] = t_obj

        t_hits: list[dict[str, Any]] = []
        for t_obj in t_candidates.values():
            it = _task_item(t_obj, is_teacher=is_teacher, score=70)
            if pq.raw:
                sc = _score_text_match(
                    pq,
                    entity_num_id=t_obj.task_id,
                    exam_number=int(t_obj.task_number or 0),
                    title=it['title'],
                    meta=f'{t_obj.source_name or ""} {it["badge"]} {it["course_title"]} задача банк',
                    body=it['subtitle'],
                )
                if sc <= 0:
                    continue
                it['score'] = sc
            t_hits.append(it)
        t_hits.sort(key=lambda x: (-x['score'], -int(x['id']) if str(x['id']).isdigit() else 0))
        all_items.extend(t_hits[:cap_per_group])

    # 7. Theory & Courses
    if want('theory') and (cat == 'theory' or pq.raw or norm_mode == 'insert_link'):
        th_q = TheoryBlock.query.options(joinedload(TheoryBlock.course))
        if not is_teacher:
            th_q = th_q.join(Course, Course.id == TheoryBlock.course_id).filter(Course.is_active.is_(True))
        denied_pairs: set[tuple[int | None, int]] = set()
        if not is_teacher and pks:
            for row in StudentTheoryAccess.query.filter(StudentTheoryAccess.student_id.in_(pks), StudentTheoryAccess.can_view.is_(False)).all():
                denied_pairs.add((row.course_id, int(row.task_number)))
        th_hits: list[dict[str, Any]] = []
        for blk in th_q.order_by(TheoryBlock.position.asc(), TheoryBlock.id.asc()).limit(250).all():
            if not is_teacher:
                if not _theory_is_published(blk.content):
                    continue
                if (blk.course_id, int(blk.task_number)) in denied_pairs or (None, int(blk.task_number)) in denied_pairs:
                    continue
            c_title = blk.course.title if blk.course else ''
            title = blk.title or f'Теория по заданию №{blk.task_number}'
            body = _clean_math_snippet(blk.content, 180)
            sc = _score_text_match(pq, entity_num_id=blk.id, exam_number=int(blk.task_number or 0), title=title, meta=f'{c_title} теория конспект №{blk.task_number}', body=f'{blk.description or ""} {body}') if pq.raw else 62
            if sc > 0:
                th_hits.append(_item(
                    entity_type='theory',
                    entity_id=str(blk.id),
                    category='theory',
                    title=title,
                    subtitle=' · '.join(x for x in [c_title, f'№{blk.task_number}' if blk.task_number else ''] if x) or 'Теория',
                    preview=_strip_html(blk.description or body, 110),
                    url=f'/theory/topic/{blk.id}' + (f'?course_id={blk.course_id}' if blk.course_id else ''),
                    icon='ph-notebook',
                    badge='Теория',
                    badge_tone='indigo',
                    score=sc,
                ))
        if cat == 'theory' or pq.raw:
            for cr in active_courses:
                sc = _score_text_match(pq, entity_num_id=cr.id, title=cr.title or '', meta=f'{cr.slug or ""} курс программа') if pq.raw else 58
                if sc > 0:
                    th_hits.append(_item(
                        entity_type='course',
                        entity_id=str(cr.id),
                        category='theory',
                        title=cr.title,
                        subtitle=cr.slug or 'Учебная программа',
                        url=f'/courses/{cr.id}' if is_teacher else '/theory',
                        icon='ph-graduation-cap',
                        badge='Курс',
                        badge_tone='sky',
                        score=sc,
                    ))
        th_hits.sort(key=lambda x: -x['score'])
        all_items.extend(th_hits[:cap_per_group if (cat == 'theory' or pq.raw) else 3])

    # 8. Files, Library Materials & Templates
    if want('files') and (cat == 'files' or pq.raw or norm_mode == 'insert_link'):
        f_hits: list[dict[str, Any]] = []
        mq = LibraryMaterial.query
        if not is_admin:
            if role == 'tutor':
                mq = mq.filter(LibraryMaterial.teacher_id == int(user.id))
            else:
                tids = _student_tutor_ids(user)
                mq = mq.filter(LibraryMaterial.is_visible_to_students.is_(True), LibraryMaterial.teacher_id.in_(tids)) if tids else mq.filter(False)
        for mat in mq.order_by(LibraryMaterial.created_at.desc()).limit(150).all():
            sc = _score_text_match(pq, entity_num_id=mat.id, title=mat.title or mat.original_filename or '', meta=f'{mat.original_filename or ""} {mat.tags or ""} {mat.category or ""} файл памятка материал', body=mat.description or '') if pq.raw else 60
            if sc > 0:
                url = f'/materials/download/{mat.id}' if mat.filename else ('/library' if is_teacher else '/storage')
                f_hits.append(_item(
                    entity_type='library_material',
                    entity_id=str(mat.id),
                    category='files',
                    title=mat.title or mat.original_filename or f'Материал #{mat.id}',
                    subtitle=' · '.join(x for x in [(mat.file_extension or '').upper(), mat.formatted_size, mat.category] if x) or 'Материал',
                    preview=_strip_html(mat.description, 100),
                    url=url,
                    icon='ph-file-pdf' if (mat.file_extension or '').lower() == 'pdf' else 'ph-folder-open',
                    badge='Материал',
                    badge_tone='slate',
                    score=sc,
                ))
        if is_teacher and (cat == 'files' or pq.raw):
            maq = MaterialAsset.query.filter(MaterialAsset.is_active.is_(True))
            if not is_admin:
                maq = maq.filter(or_(MaterialAsset.owner_user_id == int(user.id), MaterialAsset.visibility == 'shared'))
            for asset in maq.order_by(MaterialAsset.updated_at.desc()).limit(100).all():
                tags_txt = ' '.join(asset.tags) if isinstance(asset.tags, list) else str(asset.tags or '')
                sc = _score_text_match(pq, entity_num_id=asset.asset_id, title=asset.title or '', meta=f'{asset.file_name or ""} {tags_txt} файл раздатка библиотека', body=asset.description or '') if pq.raw else 56
                if sc > 0:
                    f_hits.append(_item(entity_type='material_asset', entity_id=str(asset.asset_id), category='files', title=asset.title, subtitle=asset.file_name or 'Библиотека', url=asset.file_url or '/library/materials', icon='ph-paperclip', badge='Библиотека', badge_tone='slate', score=sc))
            tplq = TaskTemplate.query.filter(TaskTemplate.is_active.is_(True))
            if not is_admin:
                tplq = tplq.filter(or_(TaskTemplate.created_by == int(user.id), and_(TaskTemplate.is_draft.is_(False), TaskTemplate.is_featured.is_(True))))
            for tpl in tplq.order_by(TaskTemplate.updated_at.desc()).limit(80).all():
                sc = _score_text_match(pq, entity_num_id=tpl.template_id, title=tpl.name or '', meta=f'{tpl.template_type or ""} {tpl.category or ""} шаблон', body=tpl.description or '') if pq.raw else 52
                if sc > 0:
                    f_hits.append(_item(entity_type='template', entity_id=str(tpl.template_id), category='files', title=tpl.name, subtitle=f'Шаблон · {_assignment_type_label(tpl.template_type)}', url=f'/templates/{tpl.template_id}', icon='ph-stack', badge='Шаблон', badge_tone='amber', score=sc))
        f_hits.sort(key=lambda x: -x['score'])
        all_items.extend(f_hits[:cap_per_group if (cat == 'files' or pq.raw) else 3])

    # 9. Notes (private teacher notes & family comments, strictly QA-filtered!)
    if want('notes') and role != 'student' and (cat == 'notes' or pq.raw):
        n_hits: list[dict[str, Any]] = []
        if is_teacher:
            niq = _filter_by_student_qa(
                TeacherStudentNoteItem.query.options(joinedload(TeacherStudentNoteItem.student)).filter(TeacherStudentNoteItem.deleted_at.is_(None)),
                TeacherStudentNoteItem.student_id,
                user,
            )
            if not is_admin:
                niq = niq.filter(TeacherStudentNoteItem.teacher_id == int(user.id))
            if pks is not None:
                niq = niq.filter(TeacherStudentNoteItem.student_id.in_(pks)) if pks else niq.filter(False)
            if ctx_sid is not None:
                niq = niq.filter(TeacherStudentNoteItem.student_id == ctx_sid)
            for ni in niq.order_by(TeacherStudentNoteItem.updated_at.desc()).limit(120).all():
                if not ni.student or not ni.student.is_active:
                    continue
                snippet = _strip_html(ni.body, 110)
                d_str = _fmt_local_date(ni.updated_at, tz_name)
                sc = _score_text_match(pq, entity_num_id=ni.id, title=snippet, meta=f'{ni.student.name or ""} {d_str} заметка приватная досье', body=ni.body or '') if pq.raw else 66
                if sc > 0:
                    n_hits.append(_item(
                        entity_type='note_item',
                        entity_id=f'item-{ni.id}',
                        category='notes',
                        title=snippet or f'Заметка #{ni.id}',
                        subtitle=' · '.join(x for x in ['Личная заметка', ni.student.name, d_str] if x),
                        url=f'/teacher/analytics?mode=custom&student_ids={ni.student_id}&tab=dossier',
                        icon='ph-lock-simple',
                        badge='Личное',
                        badge_tone='amber',
                        score=sc,
                    ))

        fcq = _filter_by_student_qa(
            FamilyLearningComment.query.filter(FamilyLearningComment.revoked_at.is_(None)),
            FamilyLearningComment.student_id,
            user,
        )
        if not is_admin:
            if role == 'tutor':
                fcq = fcq.filter(FamilyLearningComment.author_id == int(user.id))
            fcq = fcq.filter(FamilyLearningComment.student_id.in_(pks)) if pks else fcq.filter(False)
        if ctx_sid is not None:
            fcq = fcq.filter(FamilyLearningComment.student_id == ctx_sid)
        for fc in fcq.order_by(FamilyLearningComment.created_at.desc()).limit(100).all():
            st_obj = can_access_student_record(user, int(fc.student_id))
            if not st_obj:
                continue
            snippet = _strip_html(fc.body, 110)
            d_str = _fmt_local_date(fc.created_at, tz_name)
            sc = _score_text_match(pq, entity_num_id=fc.id, title=snippet, meta=f'{st_obj.name or ""} {d_str} комментарий семье', body=fc.body or '') if pq.raw else 60
            if sc > 0:
                url = f'/teacher/analytics?mode=custom&student_ids={fc.student_id}&tab=dossier' if is_teacher else '/family/learning-comments'
                n_hits.append(_item(
                    entity_type='family_comment',
                    entity_id=str(fc.id),
                    category='notes',
                    title=snippet or f'Комментарий #{fc.id}',
                    subtitle=' · '.join(x for x in ['Семье', st_obj.name, d_str] if x),
                    url=url,
                    icon='ph-chat-circle-text',
                    badge='Семье',
                    badge_tone='emerald',
                    score=sc,
                ))
        n_hits.sort(key=lambda x: -x['score'])
        all_items.extend(n_hits[:cap_per_group])

    # 10. Call Requests (strictly QA-filtered!)
    if want('requests') and role != 'student' and (cat == 'requests' or pq.raw):
        rq = _filter_by_student_qa(
            CallRequest.query.options(joinedload(CallRequest.student)),
            CallRequest.student_id,
            user,
        )
        if not is_admin:
            rq = rq.filter(CallRequest.student_id.in_(pks)) if pks else rq.filter(False)
        if ctx_sid is not None:
            rq = rq.filter(CallRequest.student_id == ctx_sid)
        r_hits: list[dict[str, Any]] = []
        for req in rq.order_by(CallRequest.created_at.desc()).limit(100).all():
            if not req.student or not req.student.is_active:
                continue
            d_str = _fmt_local_date(req.created_at, tz_name)
            snippet = _strip_html(req.message or req.teacher_response or f'Обращение #{req.id}', 110)
            sc = _score_text_match(pq, entity_num_id=req.id, title=snippet, meta=f'{req.student.name or ""} {d_str} обращение заявка созвон {req.status}', body=f'{req.message or ""} {req.teacher_response or ""}') if pq.raw else 60
            if sc > 0:
                r_hits.append(_item(
                    entity_type='call_request',
                    entity_id=str(req.id),
                    category='requests',
                    title=snippet,
                    subtitle=' · '.join(x for x in [req.student.name, d_str, req.status] if x),
                    url=f'/requests?highlight={req.id}',
                    icon='ph-tray',
                    badge='Обращение',
                    badge_tone='amber',
                    score=sc,
                ))
        r_hits.sort(key=lambda x: -x['score'])
        all_items.extend(r_hits[:cap_per_group])

    return _finish(all_items, is_empty=(not pq.raw), already_ordered=preserve_order)


# ---------------------------------------------------------------------------
# Preview resolver for BooLinks hover cards & strict RBAC + QA validation
# ---------------------------------------------------------------------------

def resolve_entity_preview(user: User | None, entity_type: str, entity_id: str) -> dict[str, Any] | None:
    if not user or not getattr(user, 'is_active', False):
        return None
    et = str(entity_type or '').strip().lower()
    eid = str(entity_id or '').strip()
    if not et or not eid:
        return None
    is_teacher = is_teacher_like(user)
    tz_name = _viewer_tz_name(user)

    if et == 'page':
        for p in get_role_pages(user):
            if p['id'] == eid:
                return {'type': 'page', 'id': eid, 'title': p['title'], 'subtitle': 'Раздел платформы', 'status': 'Доступно', 'snippet': p['subtitle'], 'url': p['url'], 'icon': p['icon']}
        return None

    if et == 'student' and eid.isdigit():
        st = can_access_student_record(user, int(eid))
        if not st:
            return None
        return {
            'type': 'student', 'id': str(st.student_id), 'title': st.name,
            'subtitle': st.category or 'Ученик', 'status': 'Активен',
            'snippet': f'ID #{st.platform_id}' if st.platform_id else 'Профиль ученика',
            'url': f'/teacher/students/{st.student_id}' if is_teacher else f'/student/{st.student_id}/analytics',
            'icon': 'ph-user',
        }

    if et == 'group' and eid.isdigit():
        grp = can_access_group_record(user, int(eid))
        if not grp:
            return None
        return {'type': 'group', 'id': str(grp.group_id), 'title': grp.title, 'subtitle': f'Группа · {grp.subject or grp.tag or ""}', 'status': grp.status or 'active', 'snippet': _strip_html(grp.description, 140), 'url': f'/groups/{grp.group_id}', 'icon': 'ph-users-three'}

    if et == 'lesson' and eid.isdigit():
        lesson = can_access_lesson_record(user, int(eid))
        if not lesson:
            return None
        d_str = _fmt_local_dt(lesson.lesson_date, tz_name)
        st_name = lesson.student.name if lesson.student else ''
        status_lbl, _ = _lesson_status_meta(lesson)
        dur = f'{int(lesson.duration)} мин' if getattr(lesson, 'duration', None) else ''
        return {
            'type': 'lesson', 'id': str(lesson.lesson_id),
            'title': lesson.topic or 'Занятие по расписанию',
            'subtitle': ' · '.join(x for x in [st_name, d_str, dur] if x),
            'status': status_lbl,
            'snippet': _extract_lesson_outcome_preview(lesson) or _strip_html(lesson.homework, 120),
            'url': f'/lesson/{lesson.lesson_id}/room', 'icon': 'ph-video-camera',
        }

    if et == 'assignment' and eid.isdigit():
        a = can_access_assignment_record(user, int(eid))
        if not a:
            return None
        issued = _fmt_local_date(a.created_at, tz_name)
        dl = _fmt_local_date(a.deadline, tz_name)
        url = f'/assignments/{a.assignment_id}'
        if not is_teacher:
            pks = get_scoped_student_pks(user) or []
            sub = Submission.query.filter(Submission.assignment_id == a.assignment_id, Submission.student_id.in_(pks), Submission.status != 'REVOKED').first() if pks else None
            if sub:
                url = f'/submissions/{sub.submission_id}'
        return {
            'type': 'assignment', 'id': str(a.assignment_id), 'title': a.title,
            'subtitle': ' · '.join(x for x in [f'Выдано {issued}' if issued else '', f'Дедлайн {dl}' if dl else 'Без дедлайна'] if x),
            'status': _assignment_type_label(a.assignment_type),
            'snippet': _strip_html(a.description, 140),
            'url': url, 'icon': 'ph-clipboard-text',
        }

    if et == 'assignment_task' and ':' in eid:
        a_part, at_part = eid.split(':', 1)
        if not (a_part.isdigit() and at_part.isdigit()):
            return None
        a = can_access_assignment_record(user, int(a_part))
        if not a:
            return None
        at = AssignmentTask.query.options(joinedload(AssignmentTask.task).joinedload(Tasks.course)).filter(
            AssignmentTask.assignment_id == a.assignment_id,
            AssignmentTask.assignment_task_id == int(at_part),
        ).first()
        if not at:
            return None
        t = at.task
        num_lbl = f'№{t.task_number}' if (t and t.task_number) else 'Задание'
        pks = get_scoped_student_pks(user)
        sub_q = Submission.query.filter(Submission.assignment_id == a.assignment_id, Submission.status != 'REVOKED')
        if pks is not None and not is_teacher:
            sub_q = sub_q.filter(Submission.student_id.in_(pks)) if pks else sub_q.filter(False)
        sub = sub_q.order_by(Submission.submission_id.asc()).first()
        url = f'/task-workspace/?context_type=submission_task&context_id={sub.submission_id}&assignment_task_id={at.assignment_task_id}' if sub else f'/assignments/{a.assignment_id}?task={at.assignment_task_id}'
        return {'type': 'assignment_task', 'id': eid, 'title': f'{a.title} · {num_lbl}', 'subtitle': f'task #{at.task_id}' if at.task_id else 'Задача в работе', 'status': num_lbl, 'snippet': _clean_math_snippet(t.content_html if t else '', 140), 'url': url, 'icon': 'ph-file-text'}

    if et == 'task' and eid.isdigit():
        t = can_access_task_record(user, int(eid))
        if not t:
            return None
        num_lbl = f'№{t.task_number}' if t.task_number else 'Авторское'
        c_title = t.course.title if t.course else (t.source_name or 'Банк задач')
        return {'type': 'task', 'id': str(t.task_id), 'title': f'Задача #{t.task_id} · {num_lbl} · {c_title}', 'subtitle': c_title, 'status': num_lbl, 'snippet': _clean_math_snippet(t.content_html, 140), 'url': f'/task-generator/bank/{t.task_id}', 'icon': 'ph-file-code'}

    if et == 'analytics_matrix':
        parts = eid.split(':')
        if len(parts) < 3 or not parts[0].isdigit() or not parts[-1].isdigit() or not is_teacher:
            return None
        sid, num = int(parts[0]), int(parts[-1])
        course_key = ':'.join(parts[1:-1])
        st = can_access_student_record(user, sid)
        if not st:
            return None
        courses = Course.query.filter(Course.is_active.is_(True)).all()
        computed = _compute_matrix_items_for_student(st, courses, tz_name, limit=1, filter_nums=[num])
        if computed:
            c = computed[0]
            return {'type': 'analytics_matrix', 'id': eid, 'title': c['title'], 'subtitle': c['subtitle'], 'status': c['badge'], 'snippet': 'Детализация номера в Аналитике 360°', 'url': c['url'], 'icon': 'ph-hash'}
        return {'type': 'analytics_matrix', 'id': eid, 'title': f'{st.name} · №{num}', 'subtitle': 'Матрица экзамена', 'status': f'№{num}', 'snippet': '', 'url': f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix&open_matrix={course_key}:{num}', 'icon': 'ph-hash'}

    if et == 'analytics_tab' and ':' in eid:
        sid_s, tab = eid.split(':', 1)
        if not sid_s.isdigit() or not is_teacher:
            return None
        st = can_access_student_record(user, int(sid_s))
        if not st:
            return None
        tab = tab if tab in {'overview', 'dossier', 'matrix', 'lessons'} else 'overview'
        lbl = {'overview': 'Аналитика 360°', 'dossier': 'Досье и заметки', 'matrix': 'Матрица экзамена', 'lessons': 'История уроков'}[tab]
        tab_q = f'&tab={tab}' if tab != 'overview' else ''
        return {'type': 'analytics_tab', 'id': eid, 'title': f'{st.name} · {lbl}', 'subtitle': 'Аналитический центр 360°', 'status': lbl, 'snippet': st.category or 'Показатели ученика', 'url': f'/teacher/analytics?mode=custom&student_ids={st.student_id}{tab_q}', 'icon': 'ph-chart-line-up'}

    if et == 'checkpoint' and eid.isdigit():
        cp = can_access_checkpoint_record(user, int(eid))
        if not cp:
            return None
        d_str = _fmt_local_date(cp.created_at, tz_name)
        return {'type': 'checkpoint', 'id': str(cp.checkpoint_id), 'title': cp.title or 'Контрольная точка', 'subtitle': ' · '.join(x for x in [cp.student.name if cp.student else '', d_str] if x), 'status': cp.grade_text or 'Точка', 'snippet': _strip_html(cp.teacher_comment or cp.note, 140), 'url': f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier' if is_teacher else f'/student/{cp.student_id}/diagnostics', 'icon': 'ph-flag-checkered'}

    if et == 'theory' and eid.isdigit():
        blk = can_access_theory_record(user, int(eid))
        if not blk:
            return None
        return {'type': 'theory', 'id': str(blk.id), 'title': blk.title or f'Теория по заданию №{blk.task_number}', 'subtitle': ' · '.join(x for x in [blk.course.title if blk.course else '', f'№{blk.task_number}' if blk.task_number else ''] if x), 'status': 'Теория', 'snippet': _clean_math_snippet(blk.description or blk.content, 140), 'url': f'/theory/topic/{blk.id}' + (f'?course_id={blk.course_id}' if blk.course_id else ''), 'icon': 'ph-notebook'}

    if et == 'course' and eid.isdigit():
        cr = Course.query.filter(Course.id == int(eid), Course.is_active.is_(True)).first()
        if not cr:
            return None
        return {'type': 'course', 'id': str(cr.id), 'title': cr.title, 'subtitle': cr.slug or 'Курс', 'status': 'Курс', 'snippet': 'Учебная программа платформы', 'url': f'/courses/{cr.id}' if is_teacher else '/theory', 'icon': 'ph-graduation-cap'}

    if et in {'library_material', 'storage_file'} and eid.isdigit():
        mat = can_access_library_material_record(user, int(eid))
        if not mat:
            return None
        return {'type': et, 'id': str(mat.id), 'title': mat.title or mat.original_filename or f'Материал #{mat.id}', 'subtitle': mat.original_filename or mat.category or 'Материал', 'status': (mat.file_extension or 'файл').upper(), 'snippet': _strip_html(mat.description or mat.tags, 140), 'url': f'/materials/download/{mat.id}' if mat.filename else ('/library' if is_teacher else '/storage'), 'icon': 'ph-folder-open'}

    if et == 'material_asset' and eid.isdigit():
        asset = can_access_material_asset_record(user, int(eid))
        if not asset:
            return None
        return {'type': 'material_asset', 'id': str(asset.asset_id), 'title': asset.title, 'subtitle': asset.file_name or 'Библиотека', 'status': asset.visibility, 'snippet': _strip_html(asset.description, 140), 'url': asset.file_url or '/library/materials', 'icon': 'ph-paperclip'}

    if et == 'workspace_file' and eid.isdigit():
        wf = can_access_workspace_file_record(user, int(eid))
        if not wf:
            return None
        return {'type': 'workspace_file', 'id': str(wf.id), 'title': wf.original_filename or wf.current_filename, 'subtitle': f'Файл · {wf.context_type}', 'status': 'Файл', 'snippet': f'Размер: {wf.file_size or 0} Б', 'url': '/workspace/files' if is_teacher else '/storage', 'icon': 'ph-file'}

    if et == 'note_item':
        found = can_access_note_item_record(user, eid)
        if not found:
            return None
        kind, obj, sid = found
        body = obj.body if kind == 'item' else obj.notes
        st = db.session.get(Student, sid)
        return {'type': 'note_item', 'id': eid, 'title': _strip_html(body, 80) or 'Личная заметка', 'subtitle': f'Приватная заметка · {st.name if st else ""}', 'status': 'Личное', 'snippet': _strip_html(body, 160), 'url': f'/teacher/analytics?mode=custom&student_ids={sid}&tab=dossier', 'icon': 'ph-lock-simple'}

    if et == 'family_comment' and eid.isdigit():
        fc = can_access_family_comment_record(user, int(eid))
        if not fc:
            return None
        st = db.session.get(Student, fc.student_id)
        return {'type': 'family_comment', 'id': str(fc.id), 'title': _strip_html(fc.body, 80) or 'Комментарий семье', 'subtitle': f'Комментарий семье · {st.name if st else ""}', 'status': 'Семье', 'snippet': _strip_html(fc.body, 160), 'url': f'/teacher/analytics?mode=custom&student_ids={fc.student_id}&tab=dossier' if is_teacher else '/family/learning-comments', 'icon': 'ph-chat-circle-text'}

    if et == 'call_request' and eid.isdigit():
        req = can_access_call_request_record(user, int(eid))
        if not req:
            return None
        return {'type': 'call_request', 'id': str(req.id), 'title': _strip_html(req.message, 80) or f'Обращение #{req.id}', 'subtitle': f'Обращение · {req.student.name if req.student else ""}', 'status': req.status, 'snippet': _strip_html(req.teacher_response or req.message, 150), 'url': f'/requests?highlight={req.id}', 'icon': 'ph-tray'}

    if et == 'template' and eid.isdigit():
        tpl = can_access_template_record(user, int(eid))
        if not tpl:
            return None
        return {'type': 'template', 'id': str(tpl.template_id), 'title': tpl.name, 'subtitle': f'Шаблон · {_assignment_type_label(tpl.template_type)}', 'status': 'Шаблон', 'snippet': _strip_html(tpl.description, 140), 'url': f'/templates/{tpl.template_id}', 'icon': 'ph-stack'}

    return None
