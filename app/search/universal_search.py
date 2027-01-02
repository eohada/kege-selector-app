"""Unified RBAC Universal Search Engine for BooStudy (v3.51.0).

Single fast, multi-token, role-aware search core powering:
1. Command palette (Ctrl+K / Cmd+K) in the top header and /admin/*
2. BooLinks (`[[type:id|Label]]`) inline picker & hover preview cards
3. Backwards-compatible `/api/global-search` endpoint

Strict invariants:
- Inactive users (`User.is_active == False`) and inactive students NEVER appear.
- QA visibility rules (`qa_visibility.py`) are respected on all student/lesson/assignment queries.
- Tutor A NEVER sees Tutor B's students, lessons, assignments, manual tasks, notes, or requests.
- Students and parents NEVER see admin pages, teacher private notes, hidden materials, or foreign students.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import Any

from flask import has_request_context
from sqlalchemy import and_, exists, or_
from sqlalchemy.orm import aliased, joinedload

from app.family_comments import FamilyLearningComment
from app.models import (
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
    apply_active_lesson_user_filter,
    apply_active_student_user_filter,
    apply_assignment_qa_filter,
    apply_lesson_qa_filter,
    apply_student_qa_filter,
    is_lesson_qa,
    is_student_qa,
)
from app.utils.relationship_scope import (
    get_visible_student_pk_ids_for_user,
    is_creator_or_admin,
)

# ---------------------------------------------------------------------------
# Role & RBAC helpers
# ---------------------------------------------------------------------------

_TAG_RE = re.compile(r'<[^>]+>')
_WS_RE = re.compile(r'\s+')
_HASH_ID_RE = re.compile(r'#(\d+)')
_NUM_RE = re.compile(r'(?:№\s*(\d+)|(?:^|\s)номер\s+(\d+))', re.IGNORECASE)
_ISO_DATE_RE = re.compile(r'\b(\d{4})-(\d{2})-(\d{2})\b')
_RU_DATE_RE = re.compile(r'\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?\b')


def _strip_html(raw: str | None, limit: int = 160) -> str:
    if not raw:
        return ''
    text = html.unescape(_TAG_RE.sub(' ', str(raw)))
    text = _WS_RE.sub(' ', text).strip()
    if len(text) > limit:
        return text[: limit - 1].rstrip() + '…'
    return text


def _theory_is_published(content: str | None) -> bool:
    text = (content or '').strip()
    if text.startswith('<!--status:draft-->'):
        return False
    if text.startswith('<!--status:published-->'):
        return True
    return bool(text)


def _get_effective_role(user: User | None) -> str:
    if not user or not getattr(user, 'is_active', False):
        return ''
    if has_request_context():
        try:
            from app.auth.rbac_utils import get_active_role
            active = str(get_active_role() or '').strip().lower()
            if active in {'creator', 'chief_admin', 'admin', 'tutor', 'teacher', 'parent', 'student'}:
                if active == 'teacher':
                    return 'tutor'
                return active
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
    if role in {'student', 'parent', 'tutor'}:
        # Respect explicit downgraded role context in UI switchers
        if role in {'student', 'parent'}:
            return False
        # Tutor active view for non-admin users is strictly tutor; real creator/admin stay admin only in admin/creator role
        if not is_creator_or_admin(user):
            return False
    return is_creator_or_admin(user) and role not in {'student', 'parent'}


def is_teacher_like(user: User | None) -> bool:
    role = _get_effective_role(user)
    return role in {'tutor', 'admin', 'chief_admin', 'creator'}


def is_student_viewer(user: User | None) -> bool:
    return _get_effective_role(user) == 'student'


def is_parent_viewer(user: User | None) -> bool:
    return _get_effective_role(user) == 'parent'


def get_scoped_student_pks(user: User | None) -> list[int] | None:
    """Return None if admin/creator (unrestricted across active students), else explicit active PK list."""
    if not user or not getattr(user, 'is_active', False):
        return []
    if is_admin_viewer(user):
        return None
    pks = get_visible_student_pk_ids_for_user(user, include_inactive=False)
    if not pks:
        return []
    # Double-verify strict active status (both Student.is_active and linked User.is_active)
    rows = (
        _active_student_query(user)
        .with_entities(Student.student_id)
        .filter(Student.student_id.in_(pks))
        .all()
    )
    return sorted({int(r[0]) for r in rows if r[0] is not None})


def _active_student_query(user: User):
    q = apply_active_student_user_filter(
        apply_student_qa_filter(
            Student.query.filter(Student.is_active.is_(True)),
            actor=user,
        )
    )
    return q


def can_access_student_record(user: User | None, student_id: int) -> Student | None:
    if not user or not getattr(user, 'is_active', False) or not student_id:
        return None
    pks = get_scoped_student_pks(user)
    if pks is not None and int(student_id) not in pks:
        return None
    return _active_student_query(user).filter(Student.student_id == int(student_id)).first()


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
    if not user or not getattr(user, 'is_active', False) or not task_id:
        return None
    if not is_teacher_like(user):
        return None
    task = Tasks.query.filter(
        Tasks.task_id == int(task_id),
        Tasks.is_active.is_(True),
        Tasks.ingest_status != 'retired_2027',
    ).first()
    if not task:
        return None
    if _is_manual_task(task) and not is_admin_viewer(user):
        if task.created_by_id != int(user.id):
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
    if not _theory_is_published(block.content):
        return None
    if not block.course or not block.course.is_active:
        return None
    # Respect StudentTheoryAccess deny rows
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
    st_rows = (
        db.session.query(Student.student_id, Student.user_id, Student.mentor_id)
        .filter(Student.student_id.in_(pks))
        .all()
    )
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
    role = _get_effective_role(user)
    if role == 'tutor':
        return mat if mat.teacher_id == int(user.id) else None
    # Student / parent: only explicitly student-visible materials from their own tutors
    if not mat.is_visible_to_students:
        return None
    tutor_ids = _student_tutor_ids(user)
    return mat if mat.teacher_id in tutor_ids else None


def can_access_material_asset_record(user: User | None, asset_id: int) -> MaterialAsset | None:
    if not user or not getattr(user, 'is_active', False) or not asset_id:
        return None
    if not is_teacher_like(user):
        return None
    asset = MaterialAsset.query.filter(
        MaterialAsset.asset_id == int(asset_id),
        MaterialAsset.is_active.is_(True),
    ).first()
    if not asset:
        return None
    if is_admin_viewer(user):
        return asset
    if asset.owner_user_id == int(user.id) or asset.visibility == 'shared':
        return asset
    return None


def can_access_workspace_file_record(user: User | None, file_id: int) -> StudentWorkspaceFile | None:
    if not user or not getattr(user, 'is_active', False) or not file_id:
        return None
    wf = db.session.get(StudentWorkspaceFile, int(file_id))
    if not wf:
        return None
    if is_admin_viewer(user):
        return wf
    if wf.user_id == int(user.id):
        return wf
    pks = get_scoped_student_pks(user) or []
    if not pks:
        return None
    allowed_uids = {
        int(row[0])
        for row in _active_student_query(user)
        .with_entities(Student.user_id)
        .filter(Student.student_id.in_(pks), Student.user_id.isnot(None))
        .all()
        if row[0] is not None
    }
    return wf if int(wf.user_id) in allowed_uids else None


def can_access_note_item_record(user: User | None, note_key: str) -> tuple[str, Any, int] | None:
    """Strictly teacher/admin ONLY. Returns (kind, obj, student_id) or None."""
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
    if is_admin_viewer(user):
        return fc
    role = _get_effective_role(user)
    if role == 'tutor':
        if fc.author_id != int(user.id):
            return None
        return fc if can_access_student_record(user, int(fc.student_id)) else None
    pks = get_scoped_student_pks(user) or []
    return fc if int(fc.student_id) in pks else None


def can_access_checkpoint_record(user: User | None, cp_id: int) -> StudentDiagnosticCheckpoint | None:
    if not user or not getattr(user, 'is_active', False) or not cp_id:
        return None
    cp = StudentDiagnosticCheckpoint.query.options(
        joinedload(StudentDiagnosticCheckpoint.student),
        joinedload(StudentDiagnosticCheckpoint.course),
    ).filter(StudentDiagnosticCheckpoint.checkpoint_id == int(cp_id)).first()
    if not cp:
        return None
    if not can_access_student_record(user, int(cp.student_id)):
        return None
    if not is_admin_viewer(user) and _get_effective_role(user) == 'tutor':
        if cp.created_by_user_id is not None and cp.created_by_user_id != int(user.id):
            return None
    return cp


def can_access_call_request_record(user: User | None, req_id: int) -> CallRequest | None:
    if not user or not getattr(user, 'is_active', False) or not req_id:
        return None
    req = CallRequest.query.options(joinedload(CallRequest.student)).filter(CallRequest.id == int(req_id)).first()
    if not req:
        return None
    if is_admin_viewer(user):
        return req
    if not can_access_student_record(user, int(req.student_id)):
        return None
    role = _get_effective_role(user)
    if role in {'student', 'parent'}:
        pks = get_scoped_student_pks(user) or []
        return req if (req.created_by_user_id == int(user.id) or int(req.student_id) in pks) else None
    return req


def can_access_group_record(user: User | None, group_id: int) -> SchoolGroup | None:
    if not user or not getattr(user, 'is_active', False) or not is_teacher_like(user) or not group_id:
        return None
    grp = db.session.get(SchoolGroup, int(group_id))
    if not grp:
        return None
    if is_admin_viewer(user):
        return grp
    return grp if grp.owner_user_id == int(user.id) else None


def can_access_template_record(user: User | None, tpl_id: int) -> TaskTemplate | None:
    if not user or not getattr(user, 'is_active', False) or not is_teacher_like(user) or not tpl_id:
        return None
    tpl = db.session.get(TaskTemplate, int(tpl_id))
    if not tpl or not tpl.is_active:
        return None
    if is_admin_viewer(user):
        return tpl
    if tpl.created_by == int(user.id):
        return tpl
    if not tpl.is_draft and tpl.is_featured:
        return tpl
    return None


# ---------------------------------------------------------------------------
# Role-based page registry
# ---------------------------------------------------------------------------

def get_role_pages(user: User | None) -> list[dict[str, Any]]:
    role = _get_effective_role(user)
    if not role:
        return []
    pages: list[dict[str, Any]] = []
    if role == 'parent':
        pages = [
            {'id': 'parent_dashboard', 'title': 'Обзор обучения', 'subtitle': 'Кабинет родителя', 'url': '/parents/dashboard', 'icon': 'ph-house', 'keywords': 'главная обзор дашборд родитель'},
            {'id': 'parent_schedule', 'title': 'Расписание и уроки', 'subtitle': 'Ближайшие и прошедшие занятия', 'url': '/parents/schedule', 'icon': 'ph-calendar-blank', 'keywords': 'расписание календарь уроки занятия'},
            {'id': 'parent_assignments', 'title': 'Домашние задания', 'subtitle': 'Работы и дедлайны', 'url': '/parents/assignments', 'icon': 'ph-check-square', 'keywords': 'дз домашние задания работы проверки'},
            {'id': 'parent_progress', 'title': 'Успеваемость', 'subtitle': 'Динамика и оценки', 'url': '/parents/progress', 'icon': 'ph-chart-line-up', 'keywords': 'успеваемость аналитика прогресс оценки баллы'},
            {'id': 'parent_finances', 'title': 'Финансы', 'subtitle': 'Баланс и история оплат', 'url': '/parents/finances', 'icon': 'ph-wallet', 'keywords': 'финансы баланс оплата уроков платежи'},
            {'id': 'family_comments', 'title': 'Комментарии от преподавателя', 'subtitle': 'Опубликованные заметки семье', 'url': '/family/learning-comments', 'icon': 'ph-chat-circle-text', 'keywords': 'комментарии отзывы обратная связь преподаватель'},
            {'id': 'profile', 'title': 'Профиль и уведомления', 'subtitle': 'Настройки аккаунта и Telegram', 'url': '/workspace/profile', 'icon': 'ph-user-circle', 'keywords': 'профиль настройки аккаунт telegram часовой пояс'},
            {'id': 'parent_faq', 'title': 'Справка', 'subtitle': 'Частые вопросы', 'url': '/parents/faq', 'icon': 'ph-question', 'keywords': 'справка помощь faq вопросы'},
        ]
    elif role == 'student':
        st_id = None
        if user and getattr(user, 'student_profile', None):
            st_id = user.student_profile.student_id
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
    else:
        # Teacher / Tutor / Admin / Creator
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
# Multi-token query parser & scoring
# ---------------------------------------------------------------------------

@dataclass
class ParsedQuery:
    raw: str
    normalized: str
    tokens: list[str] = field(default_factory=list)
    hash_ids: list[int] = field(default_factory=list)
    exam_numbers: list[int] = field(default_factory=list)
    dates: list[tuple[int, int, int | None]] = field(default_factory=list)  # (month, day, year_opt)


def parse_query(raw: str) -> ParsedQuery:
    text = str(raw or '').strip()
    pq = ParsedQuery(raw=text, normalized=text.lower())
    if not text:
        return pq

    working = text
    for m in _HASH_ID_RE.finditer(working):
        try:
            pq.hash_ids.append(int(m.group(1)))
        except ValueError:
            pass
    working = _HASH_ID_RE.sub(' ', working)

    for m in _NUM_RE.finditer(working):
        val = m.group(1) or m.group(2)
        if val:
            try:
                pq.exam_numbers.append(int(val))
            except ValueError:
                pass
    working = _NUM_RE.sub(' ', working)

    for m in _ISO_DATE_RE.finditer(working):
        try:
            y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= mo <= 12 and 1 <= d <= 31:
                pq.dates.append((mo, d, y))
        except ValueError:
            pass
    working = _ISO_DATE_RE.sub(' ', working)

    for m in _RU_DATE_RE.finditer(working):
        try:
            d, mo = int(m.group(1)), int(m.group(2))
            y_raw = m.group(3)
            y = int(y_raw) if y_raw else None
            if y is not None and y < 100:
                y += 2000
            if 1 <= mo <= 12 and 1 <= d <= 31:
                pq.dates.append((mo, d, y))
        except ValueError:
            pass
    working = _RU_DATE_RE.sub(' ', working)

    seen: set[str] = set()
    for part in re.split(r'[\s,;:/\\|()\[\]{}"\']+', working.lower()):
        tok = part.strip('.-_')
        if not tok:
            continue
        if tok not in seen:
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
    """Return >0 score if item satisfies AND-matching of query tokens/hints, else 0."""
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

    # Pure exam number query (e.g., "№7") must match exam_number or №7 in text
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

    return max(score, 10) if (score > 0 or (not pq.tokens and not pq.hash_ids and not pq.dates and not pq.exam_numbers)) else 0


def _course_key_for_course(course: Course | None) -> str:
    if not course:
        return 'course:0'
    slug = (course.slug or '').strip().lower()
    if slug:
        return f'ec:{course.id}'
    return f'ec:{course.id}'


def _student_course_hint(student: Student | None) -> tuple[str, str]:
    if not student:
        return 'all', 'Курс'
    cat = (student.category or '').upper()
    if 'ОГЭ' in cat or 'OGE' in cat:
        return 'oge_inf', 'ОГЭ Инф.'
    if 'ЕГЭ' in cat or 'EGE' in cat:
        return 'ege_inf', 'ЕГЭ Инф.'
    return 'all', student.category or 'Курс'


def _assignment_type_label(raw: str | None) -> str:
    m = {
        'homework': 'ДЗ',
        'classwork': 'Классная',
        'exam': 'Пробник',
        'test': 'КР',
        'control': 'КР',
        'practice': 'Практика',
    }
    key = str(raw or '').strip().lower()
    return m.get(key, raw or 'Работа')


def _lesson_status_label(raw: str | None) -> str:
    m = {
        'planned': 'Запланирован',
        'in_progress': 'Идёт',
        'completed': 'Проведён',
        'cancelled': 'Отменён',
        'missed': 'Пропущен',
    }
    return m.get(str(raw or '').strip().lower(), raw or '')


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
        'url': url,
        'icon': icon,
        'badge': badge,
        'score': int(score),
        'drillable': bool(drillable),
        'drill_label': drill_label or ('Внутрь' if drillable else ''),
    }
    if extra:
        d.update(extra)
    return d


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
    sub_query = Submission.query.filter(
        Submission.assignment_id == assignment.assignment_id,
        Submission.status != 'REVOKED',
    )
    if pks is not None and not is_teacher:
        sub_query = sub_query.filter(Submission.student_id.in_(pks)) if pks else sub_query.filter(False)
    preferred_sub = sub_query.order_by(Submission.submission_id.asc()).first()

    at_rows = (
        AssignmentTask.query.options(joinedload(AssignmentTask.task))
        .filter(AssignmentTask.assignment_id == assignment.assignment_id)
        .order_by(AssignmentTask.order_index.asc(), AssignmentTask.assignment_task_id.asc())
        .all()
    )

    items: list[dict[str, Any]] = []
    # Quick header action to open assignment itself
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
            score=110,
        ))

    for idx, at in enumerate(at_rows, start=1):
        t = at.task
        t_num = t.task_number if t else None
        t_id = at.task_id
        num_lbl = f'№{t_num}' if t_num else ('Авторское' if t_num == 0 else f'#{idx}')
        preview = _strip_html(t.content_html if t else '', 120)
        title = f'Задание {idx} · {num_lbl}' + (f' (task #{t_id})' if t_id else '')
        subtitle = preview or f'{assignment.title}'
        if preferred_sub:
            url = (
                f'/task-workspace/?context_type=submission_task'
                f'&context_id={preferred_sub.submission_id}'
                f'&assignment_task_id={at.assignment_task_id}'
            )
        else:
            url = f'/assignments/{assignment.assignment_id}?task={at.assignment_task_id}'

        score = 60
        if pq.raw:
            score = _score_text_match(
                pq,
                entity_num_id=int(t_id) if t_id else None,
                exam_number=int(t_num) if t_num is not None else None,
                title=title,
                meta=f'{assignment.title} {num_lbl}',
                body=preview,
            )
            if score <= 0:
                continue

        items.append(_item(
            entity_type='assignment_task',
            entity_id=f'{assignment.assignment_id}:{at.assignment_task_id}',
            category='assignments',
            title=title,
            subtitle=subtitle,
            url=url,
            icon='ph-file-text',
            badge=num_lbl,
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
    }


def _drill_student(user: User, student_id_str: str, pq: ParsedQuery) -> dict[str, Any]:
    if not str(student_id_str).isdigit():
        return {'success': False, 'error': 'Некорректный ID ученика', 'items': [], 'breadcrumb': None}
    student = can_access_student_record(user, int(student_id_str))
    if not student:
        return {'success': False, 'error': 'Нет доступа к ученику', 'items': [], 'breadcrumb': None}

    is_teacher = is_teacher_like(user)
    items: list[dict[str, Any]] = []
    sid = int(student.student_id)

    # Quick navigation links for student
    if is_teacher:
        quick_links = [
            ('analytics_tab', f'{sid}:overview', f'{student.name} · Аналитика 360°', 'Общая сводка, KPI, динамика', f'/teacher/analytics?mode=custom&student_ids={sid}', 'ph-chart-line-up', 'Аналитика'),
            ('analytics_tab', f'{sid}:dossier', f'{student.name} · Досье и заметки', 'Личные заметки, комментарии семье, точки', f'/teacher/analytics?mode=custom&student_ids={sid}&tab=dossier', 'ph-notebook', 'Досье'),
            ('analytics_tab', f'{sid}:matrix', f'{student.name} · Матрица экзамена', 'Успешность по каждому номеру', f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix', 'ph-grid-four', 'Матрица'),
            ('analytics_tab', f'{sid}:lessons', f'{student.name} · История уроков', 'Посещаемость и итоги занятий', f'/teacher/analytics?mode=custom&student_ids={sid}&tab=lessons', 'ph-calendar-check', 'Уроки'),
            ('student', str(sid), f'{student.name} · Карточка ученика', student.category or 'Профиль ученика', f'/teacher/students/{sid}', 'ph-user', 'Профиль'),
        ]
    else:
        quick_links = [
            ('student', str(sid), f'{student.name} · Аналитика', 'Статистика и прогресс', f'/student/{sid}/analytics', 'ph-chart-line-up', 'Аналитика'),
        ]

    for etype, eid, title, subtitle, url, icon, badge in quick_links:
        score = 95
        if pq.raw:
            score = _score_text_match(pq, entity_num_id=sid, title=title, meta=badge, body=subtitle)
            if score <= 0:
                continue
        items.append(_item(entity_type=etype, entity_id=eid, category='analytics', title=title, subtitle=subtitle, url=url, icon=icon, badge=badge, score=score))

    # Recent lessons for student
    lq = apply_active_lesson_user_filter(
        apply_lesson_qa_filter(Lesson.query.filter(Lesson.student_id == sid), actor=user)
    )
    if not is_admin_viewer(user) and _get_effective_role(user) == 'tutor':
        lq = lq.filter(Lesson.teacher_id == int(user.id))
    for lesson in lq.order_by(Lesson.lesson_date.desc()).limit(6).all():
        d_str = lesson.lesson_date.strftime('%d.%m.%Y') if lesson.lesson_date else ''
        d_tuple = (lesson.lesson_date.month, lesson.lesson_date.day, lesson.lesson_date.year) if lesson.lesson_date else None
        title = f'Урок {d_str} · {lesson.topic or "Без темы"}'
        subtitle = _lesson_status_label(lesson.status)
        url = f'/lesson/{lesson.lesson_id}/room'
        score = 70
        if pq.raw:
            score = _score_text_match(pq, entity_num_id=lesson.lesson_id, date_tuple=d_tuple, title=title, meta=subtitle, body=lesson.notes or '')
            if score <= 0:
                continue
        items.append(_item(entity_type='lesson', entity_id=str(lesson.lesson_id), category='lessons', title=title, subtitle=subtitle, url=url, icon='ph-video-camera', badge='Урок', score=score))

    # Exam matrix numbers (derived from active courses / tasks for this student)
    if is_teacher:
        course_rows = Course.query.filter(Course.is_active.is_(True)).order_by(Course.id.asc()).limit(3).all()
        # Infer student's primary course key matching analytics-360 conventions
        def_ckey, def_clabel = _student_course_hint(student)
        if course_rows:
            cat_low = (student.category or '').lower()
            matched_course = None
            for cr in course_rows:
                title_low = (cr.title or '').lower()
                if ('огэ' in cat_low and 'огэ' in title_low) or ('егэ' in cat_low and 'егэ' in title_low):
                    matched_course = cr
                    break
            if matched_course:
                def_ckey = f'ec:{matched_course.id}'
                def_clabel = matched_course.title

        # Collect distinct task numbers seen in student's submissions/lessons or default 1..27
        nums: set[int] = set()
        seen_nums = (
            db.session.query(Tasks.task_number)
            .join(AssignmentTask, AssignmentTask.task_id == Tasks.task_id)
            .join(Submission, Submission.assignment_id == AssignmentTask.assignment_id)
            .filter(Submission.student_id == sid, Tasks.task_number > 0, Tasks.task_number <= 30)
            .distinct()
            .all()
        )
        nums.update(int(r[0]) for r in seen_nums if r[0] is not None)
        if pq.exam_numbers:
            nums.update(n for n in pq.exam_numbers if 1 <= n <= 30)
        if not nums:
            nums = set(range(1, 13))
        for num in sorted(nums)[:27]:
            title = f'{student.name} · Аналитика №{num}'
            subtitle = f'{def_clabel} · Детализация номера в матрице'
            url = f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix&open_matrix={def_ckey}:{num}'
            score = 55
            if pq.raw:
                score = _score_text_match(pq, exam_number=num, title=title, meta=f'матрица номер {num} №{num} {def_clabel}')
                if score <= 0:
                    continue
            items.append(_item(
                entity_type='analytics_matrix',
                entity_id=f'{sid}:{def_ckey}:{num}',
                category='analytics',
                title=title,
                subtitle=subtitle,
                url=url,
                icon='ph-hash',
                badge=f'№{num}',
                score=score,
            ))

    # Recent assignments for this student
    sub_q = Submission.query.options(joinedload(Submission.assignment)).filter(
        Submission.student_id == sid,
        Submission.status != 'REVOKED',
    )
    if not is_admin_viewer(user) and _get_effective_role(user) == 'tutor':
        sub_q = sub_q.join(Assignment, Assignment.assignment_id == Submission.assignment_id).filter(Assignment.created_by_id == int(user.id))
    for sub in sub_q.order_by(Submission.submission_id.desc()).limit(5).all():
        a = sub.assignment
        if not a:
            continue
        title = a.title
        subtitle = f'{_assignment_type_label(a.assignment_type)} · {sub.status}'
        url = f'/assignments/{a.assignment_id}' if is_teacher else f'/submissions/{sub.submission_id}'
        score = 50
        if pq.raw:
            score = _score_text_match(pq, entity_num_id=a.assignment_id, title=title, meta=subtitle)
            if score <= 0:
                continue
        items.append(_item(
            entity_type='assignment',
            entity_id=str(a.assignment_id),
            category='assignments',
            title=title,
            subtitle=subtitle,
            url=url,
            icon='ph-clipboard-text',
            badge=_assignment_type_label(a.assignment_type),
            score=score,
            drillable=True,
            drill_label='Задачи',
        ))

    items.sort(key=lambda x: (-x['score'], x['title'].lower()))
    return {
        'success': True,
        'breadcrumb': {
            'type': 'student',
            'id': str(sid),
            'title': student.name,
            'subtitle': student.category or 'Ученик',
        },
        'items': items,
        'total': len(items),
    }


# ---------------------------------------------------------------------------
# Main universal search
# ---------------------------------------------------------------------------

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


def _page_item(p: dict[str, Any], score: int = 100) -> dict[str, Any]:
    browse_cat = _PAGE_TO_BROWSE_CATEGORY.get(p['id'])
    extra = {'browse_category': browse_cat} if browse_cat else None
    return _item(
        entity_type='page',
        entity_id=p['id'],
        category='pages',
        title=p['title'],
        subtitle=p['subtitle'],
        url=p['url'],
        icon=p['icon'],
        badge='Раздел',
        score=score,
        extra=extra,
    )


def _browse_category_items(
    user: User,
    category: str,
    *,
    mode: str = 'navigate',
    ctx_student: Student | None = None,
    ctx_lesson: Lesson | None = None,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Return real, fresh, RBAC-scoped entities for empty-query browsing & insert_link picker."""
    role = _get_effective_role(user)
    is_admin = is_admin_viewer(user)
    is_teacher = is_teacher_like(user)
    pks = get_scoped_student_pks(user)  # None = all active students
    ctx_sid = int(ctx_student.student_id) if ctx_student else None
    ctx_lid = int(ctx_lesson.lesson_id) if ctx_lesson else None

    if category == 'pages':
        pages = [_page_item(p, 100 - i) for i, p in enumerate(get_role_pages(user)[:limit])]
        return pages, {'pages': pages}

    if category == 'all' and mode != 'insert_link':
        pages = [_page_item(p, 100 - i) for i, p in enumerate(get_role_pages(user)[:10])]
        return pages, {'pages': pages}

    want = (lambda k: True) if category == 'all' else (lambda k: category == k)
    items: list[dict[str, Any]] = []
    cap = (lambda n: n) if category == 'all' else (lambda _: limit)

    # 1. Lessons
    if want('lessons'):
        lq = apply_active_lesson_user_filter(
            apply_lesson_qa_filter(
                Lesson.query.options(joinedload(Lesson.student)),
                actor=user,
            )
        )
        if not is_admin:
            if role == 'tutor':
                lq = lq.filter(Lesson.teacher_id == int(user.id))
            else:
                lq = lq.filter(Lesson.student_id.in_(pks)) if pks else lq.filter(False)
        rows = lq.order_by(Lesson.lesson_date.desc(), Lesson.lesson_id.desc()).limit(60).all()
        if ctx_sid is not None:
            ctx_rows = [l for l in rows if l.student_id == ctx_sid]
            other_rows = [l for l in rows if l.student_id != ctx_sid]
            ordered_lessons = (ctx_rows if category == 'all' else (ctx_rows + other_rows))[:cap(6)]
        else:
            ordered_lessons = rows[:cap(6)]
        for l_obj in ordered_lessons:
            st_name = l_obj.student.name if l_obj.student else ''
            d_short = l_obj.lesson_date.strftime('%d.%m.%Y %H:%M') if l_obj.lesson_date else ''
            score = 120 if (ctx_lid and l_obj.lesson_id == ctx_lid) else (105 if (ctx_sid and l_obj.student_id == ctx_sid) else 80)
            items.append(_item(
                entity_type='lesson',
                entity_id=str(l_obj.lesson_id),
                category='lessons',
                title=f'{l_obj.topic or f"Урок #{l_obj.lesson_id}"}',
                subtitle=' · '.join(x for x in [st_name, d_short, _lesson_status_label(l_obj.status)] if x),
                url=f'/lesson/{l_obj.lesson_id}/room',
                icon='ph-video-camera',
                badge='Урок',
                score=score,
                extra={
                    'student_name': st_name,
                    'student_id': l_obj.student_id,
                    'topic': l_obj.topic,
                    'date': d_short or None,
                    'status': l_obj.status,
                },
            ))

    # 2. Assignments (with drill-down into concrete assignment_task)
    if want('assignments'):
        aq = apply_assignment_qa_filter(
            Assignment.query.options(joinedload(Assignment.submissions).joinedload(Submission.student)),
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
        a_rows = aq.order_by(Assignment.updated_at.desc(), Assignment.assignment_id.desc()).limit(40).all()
        if ctx_sid is not None:
            ctx_a = [a for a in a_rows if any(s.student_id == ctx_sid and s.status != 'REVOKED' for s in (a.submissions or []))]
            other_a = [a for a in a_rows if a not in ctx_a]
            ordered_a = (ctx_a + other_a)[:cap(5)] if (ctx_a or category != 'all') else a_rows[:cap(5)]
        else:
            ordered_a = a_rows[:cap(5)]
        for a_obj in ordered_a:
            st_names = sorted({
                s.student.name for s in (a_obj.submissions or [])
                if s.status != 'REVOKED' and s.student and s.student.is_active and s.student.name
                and (pks is None or s.student_id in pks)
            })
            type_lbl = _assignment_type_label(a_obj.assignment_type)
            dl_str = a_obj.deadline.strftime('%d.%m.%Y') if a_obj.deadline else ''
            preferred_sub = None
            if not is_teacher and pks:
                for s in (a_obj.submissions or []):
                    if s.student_id in pks and s.status != 'REVOKED':
                        preferred_sub = s
                        break
            url = f'/submissions/{preferred_sub.submission_id}' if preferred_sub else f'/assignments/{a_obj.assignment_id}'
            is_ctx = bool(ctx_sid is not None and any(s.student_id == ctx_sid and s.status != 'REVOKED' for s in (a_obj.submissions or [])))
            items.append(_item(
                entity_type='assignment',
                entity_id=str(a_obj.assignment_id),
                category='assignments',
                title=a_obj.title or f'Работа #{a_obj.assignment_id}',
                subtitle=' · '.join(x for x in [type_lbl, dl_str, ', '.join(st_names[:2])] if x),
                url=url,
                icon='ph-clipboard-text',
                badge=type_lbl,
                score=100 if is_ctx else 75,
                drillable=True,
                drill_label='Задачи',
            ))

    # 3. Analytics (checkpoints + real matrix numbers for ctx_student / active students)
    if want('analytics'):
        target_students: list[Student] = []
        if ctx_student:
            target_students = [ctx_student]
        elif is_teacher and (pks is None or pks):
            sq = _active_student_query(user)
            if pks is not None:
                sq = sq.filter(Student.student_id.in_(pks))
            target_students = sq.order_by(Student.name.asc()).limit(3).all()

        # Checkpoints first
        if pks is None or pks:
            cpq = StudentDiagnosticCheckpoint.query.options(
                joinedload(StudentDiagnosticCheckpoint.student),
                joinedload(StudentDiagnosticCheckpoint.course),
            )
            if pks is not None:
                cpq = cpq.filter(StudentDiagnosticCheckpoint.student_id.in_(pks))
            if not is_admin and role == 'tutor':
                cpq = cpq.filter(or_(
                    StudentDiagnosticCheckpoint.created_by_user_id == int(user.id),
                    StudentDiagnosticCheckpoint.created_by_user_id.is_(None),
                ))
            cp_rows = cpq.order_by(StudentDiagnosticCheckpoint.created_at.desc()).limit(25).all()
            if ctx_sid is not None:
                cp_rows = [c for c in cp_rows if c.student_id == ctx_sid] + [c for c in cp_rows if c.student_id != ctx_sid]
            for cp in cp_rows[:cap(2)]:
                st_name = cp.student.name if cp.student else ''
                d_str = cp.created_at.strftime('%d.%m.%Y') if cp.created_at else ''
                url = f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier' if is_teacher else f'/student/{cp.student_id}/diagnostics'
                items.append(_item(
                    entity_type='checkpoint',
                    entity_id=str(cp.checkpoint_id),
                    category='analytics',
                    title=cp.title or 'Контрольная точка',
                    subtitle=' · '.join(x for x in [st_name, d_str, cp.grade_text] if x),
                    url=url,
                    icon='ph-flag-checkered',
                    badge='Точка',
                    score=108 if (ctx_sid and cp.student_id == ctx_sid) else 82,
                ))

        # Matrix numbers & analytics tabs for target students
        if is_teacher and target_students:
            course_rows = Course.query.filter(Course.is_active.is_(True)).limit(5).all()
            per_st_limit = cap(4) if len(target_students) == 1 else max(2, cap(4) // len(target_students))
            for st in target_students:
                sid = int(st.student_id)
                def_ckey, def_clabel = _student_course_hint(st)
                cat_low = (st.category or '').lower()
                for cr in course_rows:
                    tl = (cr.title or '').lower()
                    if ('огэ' in cat_low and 'огэ' in tl) or ('егэ' in cat_low and 'егэ' in tl):
                        def_ckey = f'ec:{cr.id}'
                        def_clabel = cr.title
                        break
                if category == 'analytics':
                    items.append(_item(
                        entity_type='analytics_tab',
                        entity_id=f'{sid}:matrix',
                        category='analytics',
                        title=f'{st.name} · Матрица экзамена',
                        subtitle=f'{def_clabel} · Все номера в Аналитике 360°',
                        url=f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix',
                        icon='ph-grid-four',
                        badge='Матрица',
                        score=104 if (ctx_sid and sid == ctx_sid) else 76,
                    ))
                seen_nums = [
                    int(r[0]) for r in db.session.query(Tasks.task_number)
                    .join(AssignmentTask, AssignmentTask.task_id == Tasks.task_id)
                    .join(Submission, Submission.assignment_id == AssignmentTask.assignment_id)
                    .filter(Submission.student_id == sid, Tasks.task_number > 0, Tasks.task_number <= 30)
                    .distinct()
                    .order_by(Tasks.task_number.asc())
                    .limit(per_st_limit)
                    .all()
                    if r[0] is not None
                ]
                if not seen_nums and ctx_sid and sid == ctx_sid:
                    seen_nums = [1, 2, 3, 4]
                for num in seen_nums[:per_st_limit]:
                    items.append(_item(
                        entity_type='analytics_matrix',
                        entity_id=f'{sid}:{def_ckey}:{num}',
                        category='analytics',
                        title=f'{st.name} · Аналитика №{num}',
                        subtitle=f'{def_clabel} · Матрица заданий',
                        url=f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix&open_matrix={def_ckey}:{num}',
                        icon='ph-hash',
                        badge=f'№{num}',
                        score=102 if (ctx_sid and sid == ctx_sid) else 72,
                    ))
        elif not is_teacher and ctx_student:
            sid = int(ctx_student.student_id)
            items.append(_item(
                entity_type='student',
                entity_id=str(sid),
                category='analytics',
                title=f'{ctx_student.name} · Моя аналитика',
                subtitle='Статистика и прогресс по заданиям',
                url=f'/student/{sid}/analytics',
                icon='ph-chart-line-up',
                badge='Аналитика',
                score=90,
            ))

    # 4. Students & groups
    if want('students') and role != 'student' and (category == 'students' or mode != 'insert_link' or not ctx_student):
        if pks is None or pks:
            sq = _active_student_query(user)
            if pks is not None:
                sq = sq.filter(Student.student_id.in_(pks))
            for st in sq.order_by(Student.name.asc()).limit(cap(4)).all():
                url = f'/teacher/students/{st.student_id}' if is_teacher else f'/student/{st.student_id}/analytics'
                items.append(_item(
                    entity_type='student',
                    entity_id=str(st.student_id),
                    category='students',
                    title=st.name or f'Ученик #{st.student_id}',
                    subtitle=f'{st.category or "Профиль ученика"}' + (f' · #{st.platform_id}' if st.platform_id else ''),
                    url=url,
                    icon='ph-user',
                    badge='Ученик',
                    score=106 if (ctx_sid and st.student_id == ctx_sid) else 70,
                    drillable=True,
                    drill_label='Внутрь',
                ))
        if category == 'students' and is_teacher:
            gq = SchoolGroup.query
            if not is_admin:
                gq = gq.filter(SchoolGroup.owner_user_id == int(user.id))
            for grp in gq.order_by(SchoolGroup.updated_at.desc()).limit(6).all():
                items.append(_item(
                    entity_type='group',
                    entity_id=str(grp.group_id),
                    category='students',
                    title=grp.title,
                    subtitle=f'Группа · {grp.subject or grp.tag or "Состав"}',
                    url=f'/groups/{grp.group_id}',
                    icon='ph-users-three',
                    badge='Группа',
                    score=65,
                ))

    # 5. Bank tasks
    if want('tasks') and category == 'tasks' and is_teacher:
        tq = Tasks.query.filter(Tasks.is_active.is_(True), Tasks.ingest_status != 'retired_2027')
        if not is_admin:
            tq = tq.filter(or_(
                and_(
                    or_(Tasks.bank_origin.is_(None), Tasks.bank_origin != 'manual'),
                    or_(Tasks.site_task_id.is_(None), ~Tasks.site_task_id.like('manual:%')),
                ),
                Tasks.created_by_id == int(user.id),
            ))
        for t_obj in tq.order_by(Tasks.task_id.desc()).limit(limit).all():
            preview = _strip_html(t_obj.content_html, 120)
            num_lbl = f'№{t_obj.task_number}' if t_obj.task_number else 'Авторское'
            items.append(_item(
                entity_type='task',
                entity_id=str(t_obj.task_id),
                category='tasks',
                title=f'Задача #{t_obj.task_id} · {num_lbl}',
                subtitle=preview or 'Банк задач',
                url=f'/task-generator/bank/{t_obj.task_id}',
                icon='ph-file-code',
                badge=num_lbl,
                score=70,
            ))

    # 6. Theory & courses
    if want('theory'):
        th_q = TheoryBlock.query.options(joinedload(TheoryBlock.course))
        if not is_teacher:
            th_q = th_q.join(Course, Course.id == TheoryBlock.course_id).filter(Course.is_active.is_(True))
        denied_pairs: set[tuple[int | None, int]] = set()
        if not is_teacher and pks:
            for row in StudentTheoryAccess.query.filter(
                StudentTheoryAccess.student_id.in_(pks),
                StudentTheoryAccess.can_view.is_(False),
            ).all():
                denied_pairs.add((row.course_id, int(row.task_number)))
        th_count = 0
        for blk in th_q.order_by(TheoryBlock.position.asc(), TheoryBlock.id.asc()).limit(60).all():
            if not is_teacher:
                if not _theory_is_published(blk.content):
                    continue
                if (blk.course_id, int(blk.task_number)) in denied_pairs or (None, int(blk.task_number)) in denied_pairs:
                    continue
            c_title = blk.course.title if blk.course else ''
            items.append(_item(
                entity_type='theory',
                entity_id=str(blk.id),
                category='theory',
                title=blk.title or f'Теория по заданию №{blk.task_number}',
                subtitle=' · '.join(x for x in [c_title, f'№{blk.task_number}' if blk.task_number else ''] if x) or 'Теория',
                url=f'/theory/topic/{blk.id}' + (f'?course_id={blk.course_id}' if blk.course_id else ''),
                icon='ph-notebook',
                badge='Теория',
                score=62,
            ))
            th_count += 1
            if th_count >= cap(3):
                break
        if category == 'theory':
            for cr in Course.query.filter(Course.is_active.is_(True)).order_by(Course.title.asc()).limit(6).all():
                items.append(_item(
                    entity_type='course',
                    entity_id=str(cr.id),
                    category='theory',
                    title=cr.title,
                    subtitle=cr.slug or 'Учебная программа',
                    url=f'/courses/{cr.id}' if is_teacher else '/theory',
                    icon='ph-graduation-cap',
                    badge='Курс',
                    score=58,
                ))

    # 7. Files & materials
    if want('files'):
        mq = LibraryMaterial.query
        if not is_admin:
            if role == 'tutor':
                mq = mq.filter(LibraryMaterial.teacher_id == int(user.id))
            else:
                tutor_ids = _student_tutor_ids(user)
                mq = mq.filter(LibraryMaterial.is_visible_to_students.is_(True), LibraryMaterial.teacher_id.in_(tutor_ids)) if tutor_ids else mq.filter(False)
        for mat in mq.order_by(LibraryMaterial.created_at.desc()).limit(cap(3)).all():
            url = f'/materials/download/{mat.id}' if mat.filename else ('/library' if is_teacher else '/storage')
            items.append(_item(
                entity_type='library_material',
                entity_id=str(mat.id),
                category='files',
                title=mat.title or mat.original_filename or f'Материал #{mat.id}',
                subtitle=' · '.join(x for x in [mat.category or 'Материал', mat.formatted_size] if x),
                url=url,
                icon='ph-file-pdf' if (mat.file_extension or '').lower() == 'pdf' else 'ph-folder-open',
                badge='Материал',
                score=60,
            ))
        if category == 'files' and is_teacher:
            maq = MaterialAsset.query.filter(MaterialAsset.is_active.is_(True))
            if not is_admin:
                maq = maq.filter(or_(MaterialAsset.owner_user_id == int(user.id), MaterialAsset.visibility == 'shared'))
            for asset in maq.order_by(MaterialAsset.updated_at.desc()).limit(8).all():
                items.append(_item(
                    entity_type='material_asset',
                    entity_id=str(asset.asset_id),
                    category='files',
                    title=asset.title,
                    subtitle=asset.file_name or 'Материал библиотеки',
                    url=asset.file_url or '/library/materials',
                    icon='ph-paperclip',
                    badge='Библиотека',
                    score=56,
                ))
        if category == 'files':
            wfq = StudentWorkspaceFile.query
            if not is_admin:
                allowed_uids = [int(user.id)]
                if pks:
                    allowed_uids.extend(
                        int(r[0]) for r in _active_student_query(user)
                        .with_entities(Student.user_id)
                        .filter(Student.student_id.in_(pks), Student.user_id.isnot(None))
                        .all()
                        if r[0] is not None
                    )
                wfq = wfq.filter(StudentWorkspaceFile.user_id.in_(list(set(allowed_uids))))
            for wf in wfq.order_by(StudentWorkspaceFile.updated_at.desc()).limit(6).all():
                fname = wf.original_filename or wf.current_filename or f'Файл #{wf.id}'
                items.append(_item(
                    entity_type='workspace_file',
                    entity_id=str(wf.id),
                    category='files',
                    title=fname,
                    subtitle=f'Файл · {wf.context_type or "workspace"}',
                    url='/workspace/files' if is_teacher else '/storage',
                    icon='ph-file',
                    badge='Файл',
                    score=54,
                ))

    # 8. Notes (private teacher notes & family comments)
    if want('notes') and category == 'notes' and role != 'student':
        if is_teacher:
            niq = TeacherStudentNoteItem.query.options(joinedload(TeacherStudentNoteItem.student)).filter(
                TeacherStudentNoteItem.deleted_at.is_(None),
            )
            if not is_admin:
                niq = niq.filter(TeacherStudentNoteItem.teacher_id == int(user.id))
            if pks is not None:
                niq = niq.filter(TeacherStudentNoteItem.student_id.in_(pks)) if pks else niq.filter(False)
            for ni in niq.order_by(TeacherStudentNoteItem.updated_at.desc()).limit(12).all():
                if not ni.student or not ni.student.is_active:
                    continue
                items.append(_item(
                    entity_type='note_item',
                    entity_id=f'item-{ni.id}',
                    category='notes',
                    title=_strip_html(ni.body, 110) or f'Заметка #{ni.id}',
                    subtitle=f'Личная заметка · {ni.student.name}',
                    url=f'/teacher/analytics?mode=custom&student_ids={ni.student_id}&tab=dossier',
                    icon='ph-lock-simple',
                    badge='Личное',
                    score=95 if (ctx_sid and ni.student_id == ctx_sid) else 66,
                ))
        fcq = FamilyLearningComment.query.filter(FamilyLearningComment.revoked_at.is_(None))
        if not is_admin:
            if role == 'tutor':
                fcq = fcq.filter(FamilyLearningComment.author_id == int(user.id))
                fcq = fcq.filter(FamilyLearningComment.student_id.in_(pks)) if pks else fcq.filter(False)
            else:
                fcq = fcq.filter(FamilyLearningComment.student_id.in_(pks)) if pks else fcq.filter(False)
        for fc in fcq.order_by(FamilyLearningComment.created_at.desc()).limit(10).all():
            st_obj = can_access_student_record(user, int(fc.student_id))
            if not st_obj:
                continue
            url = f'/teacher/analytics?mode=custom&student_ids={fc.student_id}&tab=dossier' if is_teacher else '/family/learning-comments'
            items.append(_item(
                entity_type='family_comment',
                entity_id=str(fc.id),
                category='notes',
                title=_strip_html(fc.body, 110) or f'Комментарий #{fc.id}',
                subtitle=f'Семье · {st_obj.name}',
                url=url,
                icon='ph-chat-circle-text',
                badge='Семье',
                score=90 if (ctx_sid and fc.student_id == ctx_sid) else 60,
            ))

    # 9. Requests
    if want('requests') and category == 'requests' and role != 'student':
        rq = CallRequest.query.options(joinedload(CallRequest.student))
        if not is_admin:
            rq = rq.filter(CallRequest.student_id.in_(pks)) if pks else rq.filter(False)
        for req in rq.order_by(CallRequest.created_at.desc()).limit(limit).all():
            if not req.student or not req.student.is_active:
                continue
            d_str = req.created_at.strftime('%d.%m.%Y') if req.created_at else ''
            items.append(_item(
                entity_type='call_request',
                entity_id=str(req.id),
                category='requests',
                title=_strip_html(req.message or req.teacher_response or f'Обращение #{req.id}', 110),
                subtitle=' · '.join(x for x in [req.student.name, d_str, req.status] if x),
                url=f'/requests?highlight={req.id}',
                icon='ph-tray',
                badge='Обращение',
                score=88 if (ctx_sid and req.student_id == ctx_sid) else 60,
            ))

    items.sort(key=lambda x: (-x['score'], x['title'].lower()))
    final_items = items[:limit]
    groups: dict[str, list[dict[str, Any]]] = {}
    for it in final_items:
        groups.setdefault(it['category'], []).append(it)
    return final_items, groups


def universal_search(
    user: User | None,
    query: str = '',
    *,
    category: str = 'all',
    mode: str = 'navigate',
    context_student_id: int | None = None,
    context_lesson_id: int | None = None,
    drill_type: str = '',
    drill_id: str = '',
    limit_per_group: int = 8,
    total_limit: int = 60,
) -> dict[str, Any]:
    if not user or not getattr(user, 'is_active', False):
        return {'success': False, 'error': 'Требуется авторизация', 'items': [], 'groups': {}, 'total': 0}

    norm_mode = 'insert_link' if str(mode or '').strip().lower() in ('insert_link', 'picker') else 'navigate'
    cat = str(category or 'all').strip().lower() or 'all'
    available_cats = get_available_categories(user)
    allowed_cat_keys = {c['key'] for c in available_cats}
    if cat not in allowed_cat_keys:
        cat = 'all'

    ctx_lesson = can_access_lesson_record(user, int(context_lesson_id)) if context_lesson_id else None
    ctx_student = can_access_student_record(user, int(context_student_id)) if context_student_id else None
    if not ctx_student and ctx_lesson and ctx_lesson.student_id:
        ctx_student = can_access_student_record(user, int(ctx_lesson.student_id))

    pq = parse_query(query)

    if drill_type and drill_id:
        dt = drill_type.strip().lower()
        if dt == 'assignment':
            res = _drill_assignment(user, drill_id, pq)
        elif dt == 'student':
            res = _drill_student(user, drill_id, pq)
        else:
            res = {'success': False, 'error': 'Неизвестный тип перехода', 'items': [], 'breadcrumb': None}
        res['categories'] = available_cats
        res['query'] = pq.raw
        res['mode'] = norm_mode
        res['drill_type'] = dt
        res['drill_id'] = str(drill_id)
        return res

    role = _get_effective_role(user)
    is_admin = is_admin_viewer(user)
    is_teacher = is_teacher_like(user)
    pks = get_scoped_student_pks(user)  # None = all active students

    # Empty query: browse real entities for selected category / insert_link context!
    if not pq.raw:
        browse_items, browse_groups = _browse_category_items(
            user,
            cat,
            mode=norm_mode,
            ctx_student=ctx_student,
            ctx_lesson=ctx_lesson,
            limit=20,
        )
        return {
            'success': True,
            'query': '',
            'category': cat,
            'mode': norm_mode,
            'context_student_id': int(ctx_student.student_id) if ctx_student else None,
            'context_student_name': ctx_student.name if ctx_student else None,
            'categories': available_cats,
            'items': browse_items,
            'groups': browse_groups,
            'total': len(browse_items),
            'is_empty_query': True,
        }

    all_items: list[dict[str, Any]] = []
    want = lambda k: cat == 'all' or cat == k

    # 1. Pages
    if want('pages'):
        page_hits: list[dict[str, Any]] = []
        for p in get_role_pages(user):
            sc = _score_text_match(pq, title=p['title'], meta=p['keywords'], body=p['subtitle'], allow_partial_when_structured=False)
            if sc > 0:
                page_hits.append(_page_item(p, sc))
        page_hits.sort(key=lambda x: -x['score'])
        all_items.extend(page_hits[:limit_per_group])

    # 2. Students & Groups (also cached for smart multi-token matching in lessons/assignments/analytics!)
    matched_students: list[Student] = []
    visible_students_for_hints: list[Student] = []
    if pks is None or pks:
        sq_base = _active_student_query(user)
        if pks is not None:
            sq_base = sq_base.filter(Student.student_id.in_(pks))
        visible_students_for_hints = sq_base.order_by(Student.name.asc()).limit(120).all()

    for st in visible_students_for_hints:
        meta = f'{st.category or ""} {st.platform_id or ""}'
        sc = _score_text_match(pq, entity_num_id=int(st.student_id), title=st.name or '', meta=meta)
        if sc > 0:
            matched_students.append(st)
        elif pq.tokens:
            # Partial student match if any non-date/non-numeric token matches student's name
            name_low = (st.name or '').lower()
            if any(tok in name_low for tok in pq.tokens if not tok.isdigit() and len(tok) >= 2):
                matched_students.append(st)

    if want('students') and role != 'student':
        st_hits: list[dict[str, Any]] = []
        for st in visible_students_for_hints:
            meta = f'{st.category or ""} {st.platform_id or ""}'
            sc = _score_text_match(pq, entity_num_id=int(st.student_id), title=st.name or '', meta=meta)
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
                    score=sc + 10,
                    drillable=True,
                    drill_label='Внутрь',
                    extra={'name': st.name, 'platform_id': st.platform_id, 'is_active': st.is_active, 'is_qa': is_student_qa(st)},
                ))
        st_hits.sort(key=lambda x: -x['score'])
        all_items.extend(st_hits[:limit_per_group])

        if is_teacher:
            gq = SchoolGroup.query
            if not is_admin:
                gq = gq.filter(SchoolGroup.owner_user_id == int(user.id))
            grp_hits: list[dict[str, Any]] = []
            for grp in gq.order_by(SchoolGroup.updated_at.desc()).limit(60).all():
                sc = _score_text_match(pq, entity_num_id=int(grp.group_id), title=grp.title or '', meta=f'{grp.subject or ""} {grp.tag or ""}', body=grp.description or '')
                if sc > 0:
                    grp_hits.append(_item(
                        entity_type='group',
                        entity_id=str(grp.group_id),
                        category='students',
                        title=grp.title,
                        subtitle=f'Группа · {grp.subject or grp.tag or "Состав"}',
                        url=f'/groups/{grp.group_id}',
                        icon='ph-users-three',
                        badge='Группа',
                        score=sc,
                    ))
            grp_hits.sort(key=lambda x: -x['score'])
            all_items.extend(grp_hits[:4])

    # 3. Smart Analytics (Student №N + diagnostic checkpoints)
    if want('analytics'):
        a_hits: list[dict[str, Any]] = []
        # Checkpoints
        if pks is None or pks:
            cpq = StudentDiagnosticCheckpoint.query.options(
                joinedload(StudentDiagnosticCheckpoint.student),
                joinedload(StudentDiagnosticCheckpoint.course),
            )
            if pks is not None:
                cpq = cpq.filter(StudentDiagnosticCheckpoint.student_id.in_(pks))
            if not is_admin and role == 'tutor':
                cpq = cpq.filter(or_(
                    StudentDiagnosticCheckpoint.created_by_user_id == int(user.id),
                    StudentDiagnosticCheckpoint.created_by_user_id.is_(None),
                ))
            for cp in cpq.order_by(StudentDiagnosticCheckpoint.created_at.desc()).limit(100).all():
                st_name = cp.student.name if cp.student else ''
                c_title = cp.course.title if cp.course else ''
                d_str = cp.created_at.strftime('%d.%m.%Y') if cp.created_at else ''
                d_tuple = (cp.created_at.month, cp.created_at.day, cp.created_at.year) if cp.created_at else None
                meta = f'{st_name} {c_title} {d_str} контрольная точка диагностика'
                body = f'{cp.teacher_comment or ""} {cp.note or ""} {cp.grade_text or ""}'
                sc = _score_text_match(pq, entity_num_id=int(cp.checkpoint_id), date_tuple=d_tuple, title=cp.title or 'Контрольная точка', meta=meta, body=body)
                if sc > 0:
                    url = (
                        f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier'
                        if is_teacher
                        else f'/student/{cp.student_id}/diagnostics'
                    )
                    a_hits.append(_item(
                        entity_type='checkpoint',
                        entity_id=str(cp.checkpoint_id),
                        category='analytics',
                        title=cp.title or 'Контрольная точка',
                        subtitle=' · '.join(x for x in [st_name, d_str, cp.grade_text] if x),
                        url=url,
                        icon='ph-flag-checkered',
                        badge='Точка',
                        score=sc,
                    ))

        # Dynamic smart student × exam number links (e.g., "кухальская №7", "вика аналитика")
        if is_teacher and visible_students_for_hints and (pq.exam_numbers or any(w in pq.normalized for w in ('аналит', 'матриц', 'досье', 'посещ'))):
            course_rows = Course.query.filter(Course.is_active.is_(True)).limit(5).all()
            for st in matched_students[:5]:
                def_ckey, def_clabel = _student_course_hint(st)
                cat_low = (st.category or '').lower()
                for cr in course_rows:
                    tl = (cr.title or '').lower()
                    if ('огэ' in cat_low and 'огэ' in tl) or ('егэ' in cat_low and 'егэ' in tl):
                        def_ckey = f'ec:{cr.id}'
                        def_clabel = cr.title
                        break
                if pq.exam_numbers:
                    for num in pq.exam_numbers[:3]:
                        if 1 <= num <= 30:
                            a_hits.append(_item(
                                entity_type='analytics_matrix',
                                entity_id=f'{st.student_id}:{def_ckey}:{num}',
                                category='analytics',
                                title=f'{st.name} · Аналитика №{num}',
                                subtitle=f'{def_clabel} · Матрица заданий',
                                url=f'/teacher/analytics?mode=custom&student_ids={st.student_id}&tab=matrix&open_matrix={def_ckey}:{num}',
                                icon='ph-hash',
                                badge=f'№{num}',
                                score=105,
                            ))
                else:
                    tab = 'matrix' if 'матриц' in pq.normalized else ('dossier' if 'досье' in pq.normalized else ('lessons' if 'посещ' in pq.normalized else 'overview'))
                    tab_lbl = {'matrix': 'Матрица', 'dossier': 'Досье', 'lessons': 'Посещаемость', 'overview': 'Аналитика 360°'}[tab]
                    tab_q = f'&tab={tab}' if tab != 'overview' else ''
                    a_hits.append(_item(
                        entity_type='analytics_tab',
                        entity_id=f'{st.student_id}:{tab}',
                        category='analytics',
                        title=f'{st.name} · {tab_lbl}',
                        subtitle='Аналитический центр 360°',
                        url=f'/teacher/analytics?mode=custom&student_ids={st.student_id}{tab_q}',
                        icon='ph-chart-line-up',
                        badge='Аналитика',
                        score=95,
                    ))

        a_hits.sort(key=lambda x: -x['score'])
        all_items.extend(a_hits[:limit_per_group])

    # 4. Lessons (multi-token across student name, topic, date, notes, outcome)
    if want('lessons'):
        lq = apply_active_lesson_user_filter(
            apply_lesson_qa_filter(
                Lesson.query.options(joinedload(Lesson.student)),
                actor=user,
            )
        )
        if not is_admin:
            if role == 'tutor':
                lq = lq.filter(Lesson.teacher_id == int(user.id))
            else:
                if not pks:
                    lq = lq.filter(False)
                else:
                    lq = lq.filter(Lesson.student_id.in_(pks))

        # Prefetch recent lessons + any hash_id matches
        candidate_lessons: dict[int, Lesson] = {}
        if pq.hash_ids:
            for l_obj in lq.filter(Lesson.lesson_id.in_(pq.hash_ids)).all():
                candidate_lessons[l_obj.lesson_id] = l_obj
        for l_obj in lq.order_by(Lesson.lesson_date.desc()).limit(250).all():
            candidate_lessons[l_obj.lesson_id] = l_obj

        l_hits: list[dict[str, Any]] = []
        for l_obj in candidate_lessons.values():
            st_name = l_obj.student.name if l_obj.student else ''
            d_str = l_obj.lesson_date.strftime('%d.%m.%Y %H:%M') if l_obj.lesson_date else ''
            d_tuple = (l_obj.lesson_date.month, l_obj.lesson_date.day, l_obj.lesson_date.year) if l_obj.lesson_date else None
            meta = f'{st_name} {d_str} {_lesson_status_label(l_obj.status)} урок занятие'
            body = f'{l_obj.notes or ""} {l_obj.homework or ""}'
            sc = _score_text_match(pq, entity_num_id=int(l_obj.lesson_id), date_tuple=d_tuple, title=l_obj.topic or f'Урок #{l_obj.lesson_id}', meta=meta, body=body)
            if sc > 0:
                l_hits.append(_item(
                    entity_type='lesson',
                    entity_id=str(l_obj.lesson_id),
                    category='lessons',
                    title=l_obj.topic or f'Урок #{l_obj.lesson_id}',
                    subtitle=' · '.join(x for x in [st_name, l_obj.lesson_date.strftime('%d.%m.%Y') if l_obj.lesson_date else '', _lesson_status_label(l_obj.status)] if x),
                    url=f'/lesson/{l_obj.lesson_id}/room',
                    icon='ph-video-camera',
                    badge='Урок',
                    score=sc,
                    extra={
                        'student_name': st_name,
                        'student_id': l_obj.student_id,
                        'topic': l_obj.topic,
                        'date': d_str or None,
                        'status': l_obj.status,
                        'is_qa': is_lesson_qa(l_obj),
                        'analytics_url': f'/teacher/analytics?mode=custom&student_ids={l_obj.student_id}&tab=lessons&open_lesson={l_obj.lesson_id}' if (is_teacher and l_obj.student_id) else None,
                    },
                ))
        l_hits.sort(key=lambda x: -x['score'])
        all_items.extend(l_hits[:limit_per_group])

    # 5. Assignments (with drill-down into concrete assignment tasks!)
    if want('assignments'):
        aq = apply_assignment_qa_filter(
            Assignment.query.options(
                joinedload(Assignment.submissions).joinedload(Submission.student),
            ),
            actor=user,
        )
        if not is_admin:
            if role == 'tutor':
                aq = aq.filter(Assignment.created_by_id == int(user.id))
            else:
                if not pks:
                    aq = aq.filter(False)
                else:
                    sub_exists = exists().where(and_(
                        Submission.assignment_id == Assignment.assignment_id,
                        Submission.student_id.in_(pks),
                        Submission.status != 'REVOKED',
                    ))
                    aq = aq.filter(sub_exists)

        candidate_assignments: dict[int, Assignment] = {}
        if pq.hash_ids:
            for a_obj in aq.filter(Assignment.assignment_id.in_(pq.hash_ids)).all():
                candidate_assignments[a_obj.assignment_id] = a_obj
        for a_obj in aq.order_by(Assignment.updated_at.desc()).limit(200).all():
            candidate_assignments[a_obj.assignment_id] = a_obj

        a_list: list[dict[str, Any]] = []
        for a_obj in candidate_assignments.values():
            st_names = sorted({
                s.student.name for s in (a_obj.submissions or [])
                if s.status != 'REVOKED' and s.student and s.student.is_active and s.student.name
                and (pks is None or s.student_id in pks)
            })
            type_lbl = _assignment_type_label(a_obj.assignment_type)
            dl_str = a_obj.deadline.strftime('%d.%m.%Y') if a_obj.deadline else ''
            dl_tuple = (a_obj.deadline.month, a_obj.deadline.day, a_obj.deadline.year) if a_obj.deadline else None
            meta = f'{type_lbl} {a_obj.assignment_type or ""} {" ".join(st_names)} {dl_str} работа дз'
            sc = _score_text_match(pq, entity_num_id=int(a_obj.assignment_id), date_tuple=dl_tuple, title=a_obj.title or '', meta=meta, body=a_obj.description or '')
            if sc > 0:
                preferred_sub = None
                if not is_teacher and pks:
                    for s in (a_obj.submissions or []):
                        if s.student_id in pks and s.status != 'REVOKED':
                            preferred_sub = s
                            break
                url = f'/submissions/{preferred_sub.submission_id}' if preferred_sub else f'/assignments/{a_obj.assignment_id}'
                sub_text = ' · '.join(x for x in [type_lbl, dl_str, ', '.join(st_names[:2])] if x)
                a_list.append(_item(
                    entity_type='assignment',
                    entity_id=str(a_obj.assignment_id),
                    category='assignments',
                    title=a_obj.title or f'Работа #{a_obj.assignment_id}',
                    subtitle=sub_text,
                    url=url,
                    icon='ph-clipboard-text',
                    badge=type_lbl,
                    score=sc,
                    drillable=True,
                    drill_label='Задачи',
                    extra={
                        'description': a_obj.description or '',
                        'assignment_type': a_obj.assignment_type,
                        'deadline': dl_str or None,
                    },
                ))
        a_list.sort(key=lambda x: -x['score'])
        all_items.extend(a_list[:limit_per_group])

    # 6. Tasks Bank (strictly teacher/admin + manual:% isolation)
    if want('tasks') and is_teacher:
        tq = Tasks.query.filter(Tasks.is_active.is_(True), Tasks.ingest_status != 'retired_2027')
        if not is_admin:
            tq = tq.filter(or_(
                and_(
                    or_(Tasks.bank_origin.is_(None), Tasks.bank_origin != 'manual'),
                    or_(Tasks.site_task_id.is_(None), ~Tasks.site_task_id.like('manual:%')),
                ),
                Tasks.created_by_id == int(user.id),
            ))

        t_candidates: dict[int, Tasks] = {}
        ids_to_lookup = list(pq.hash_ids)
        for tok in pq.tokens:
            if tok.isdigit() and len(tok) >= 2:
                ids_to_lookup.append(int(tok))
        if ids_to_lookup:
            for t_obj in tq.filter(Tasks.task_id.in_(ids_to_lookup)).limit(12).all():
                t_candidates[t_obj.task_id] = t_obj
            for t_obj in tq.filter(Tasks.site_task_id.in_([str(i) for i in ids_to_lookup])).limit(6).all():
                t_candidates[t_obj.task_id] = t_obj
        if pq.exam_numbers:
            for t_obj in tq.filter(Tasks.task_number.in_(pq.exam_numbers)).limit(20).all():
                t_candidates[t_obj.task_id] = t_obj
        text_tokens = [tok for tok in pq.tokens if not tok.isdigit() and len(tok) >= 2]
        if text_tokens:
            cond = and_(*[Tasks.content_html.ilike(f'%{tok}%') for tok in text_tokens[:4]])
            for t_obj in tq.filter(cond).limit(20).all():
                t_candidates[t_obj.task_id] = t_obj

        t_hits: list[dict[str, Any]] = []
        for t_obj in t_candidates.values():
            preview = _strip_html(t_obj.content_html, 130)
            num_lbl = f'№{t_obj.task_number}' if t_obj.task_number else 'Авторское'
            title = f'Задача #{t_obj.task_id} · {num_lbl}'
            sc = _score_text_match(pq, entity_num_id=int(t_obj.task_id), exam_number=int(t_obj.task_number or 0), title=title, meta=f'{t_obj.source_name or ""} {num_lbl} задача банк', body=preview)
            if sc > 0:
                t_hits.append(_item(
                    entity_type='task',
                    entity_id=str(t_obj.task_id),
                    category='tasks',
                    title=title,
                    subtitle=preview or 'Банк задач',
                    url=f'/task-generator/bank/{t_obj.task_id}',
                    icon='ph-file-code',
                    badge=num_lbl,
                    score=sc,
                    extra={
                        'site_task_id': t_obj.site_task_id,
                        'task_number': t_obj.task_number,
                        'content_preview': preview,
                    },
                ))
        t_hits.sort(key=lambda x: -x['score'])
        all_items.extend(t_hits[:limit_per_group])

    # 7. Theory & Courses
    if want('theory'):
        th_q = TheoryBlock.query.options(joinedload(TheoryBlock.course))
        if not is_teacher:
            th_q = th_q.join(Course, Course.id == TheoryBlock.course_id).filter(Course.is_active.is_(True))
        denied_pairs: set[tuple[int | None, int]] = set()
        if not is_teacher and pks:
            for row in StudentTheoryAccess.query.filter(
                StudentTheoryAccess.student_id.in_(pks),
                StudentTheoryAccess.can_view.is_(False),
            ).all():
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
            body = _strip_html(blk.content, 240)
            sc = _score_text_match(pq, entity_num_id=int(blk.id), exam_number=int(blk.task_number or 0), title=title, meta=f'{c_title} теория конспект №{blk.task_number}', body=f'{blk.description or ""} {body}')
            if sc > 0:
                th_hits.append(_item(
                    entity_type='theory',
                    entity_id=str(blk.id),
                    category='theory',
                    title=title,
                    subtitle=' · '.join(x for x in [c_title, f'№{blk.task_number}' if blk.task_number else ''] if x) or 'Теория',
                    url=f'/theory/topic/{blk.id}' + (f'?course_id={blk.course_id}' if blk.course_id else ''),
                    icon='ph-notebook',
                    badge='Теория',
                    score=sc,
                    extra={'task_number': blk.task_number},
                ))
        th_hits.sort(key=lambda x: -x['score'])
        all_items.extend(th_hits[:limit_per_group])

        # Courses
        cq = Course.query.filter(Course.is_active.is_(True))
        c_hits: list[dict[str, Any]] = []
        for cr in cq.order_by(Course.title.asc()).limit(60).all():
            sc = _score_text_match(pq, entity_num_id=int(cr.id), title=cr.title or '', meta=f'{cr.slug or ""} курс программа')
            if sc > 0:
                c_hits.append(_item(
                    entity_type='course',
                    entity_id=str(cr.id),
                    category='theory',
                    title=cr.title,
                    subtitle=cr.slug or 'Учебная программа',
                    url=f'/courses/{cr.id}' if is_teacher else '/theory',
                    icon='ph-graduation-cap',
                    badge='Курс',
                    score=sc,
                    extra={'slug': cr.slug},
                ))
        c_hits.sort(key=lambda x: -x['score'])
        all_items.extend(c_hits[:4])

    # 8. Files, Library Materials, MaterialAssets, Templates
    if want('files'):
        f_hits: list[dict[str, Any]] = []
        # LibraryMaterial
        mq = LibraryMaterial.query
        if not is_admin:
            if role == 'tutor':
                mq = mq.filter(LibraryMaterial.teacher_id == int(user.id))
            else:
                tutor_ids = _student_tutor_ids(user)
                if tutor_ids:
                    mq = mq.filter(LibraryMaterial.is_visible_to_students.is_(True), LibraryMaterial.teacher_id.in_(tutor_ids))
                else:
                    mq = mq.filter(False)
        for mat in mq.order_by(LibraryMaterial.created_at.desc()).limit(150).all():
            meta = f'{mat.original_filename or ""} {mat.filename or ""} {mat.tags or ""} {mat.category or ""} файл памятка материал библиотека'
            sc = _score_text_match(pq, entity_num_id=int(mat.id), title=mat.title or mat.original_filename or '', meta=meta, body=mat.description or '')
            if sc > 0:
                url = f'/materials/download/{mat.id}' if mat.filename else ('/library' if is_teacher else '/storage')
                f_hits.append(_item(
                    entity_type='library_material',
                    entity_id=str(mat.id),
                    category='files',
                    title=mat.title or mat.original_filename or f'Материал #{mat.id}',
                    subtitle=' · '.join(x for x in [mat.category or 'Материал', mat.formatted_size] if x),
                    url=url,
                    icon='ph-file-pdf' if (mat.file_extension or '').lower() == 'pdf' else 'ph-folder-open',
                    badge='Материал',
                    score=sc,
                    extra={'filename': mat.original_filename or mat.filename},
                ))

        # MaterialAsset (teachers/admins only)
        if is_teacher:
            maq = MaterialAsset.query.filter(MaterialAsset.is_active.is_(True))
            if not is_admin:
                maq = maq.filter(or_(MaterialAsset.owner_user_id == int(user.id), MaterialAsset.visibility == 'shared'))
            for asset in maq.order_by(MaterialAsset.updated_at.desc()).limit(100).all():
                tags_txt = ' '.join(asset.tags) if isinstance(asset.tags, list) else str(asset.tags or '')
                sc = _score_text_match(pq, entity_num_id=int(asset.asset_id), title=asset.title or '', meta=f'{asset.file_name or ""} {tags_txt} файл раздатка библиотека', body=asset.description or '')
                if sc > 0:
                    f_hits.append(_item(
                        entity_type='material_asset',
                        entity_id=str(asset.asset_id),
                        category='files',
                        title=asset.title,
                        subtitle=asset.file_name or 'Материал библиотеки',
                        url=asset.file_url or '/library/materials',
                        icon='ph-paperclip',
                        badge='Библиотека',
                        score=sc,
                    ))

            # TaskTemplate
            tplq = TaskTemplate.query.filter(TaskTemplate.is_active.is_(True))
            if not is_admin:
                tplq = tplq.filter(or_(
                    TaskTemplate.created_by == int(user.id),
                    and_(TaskTemplate.is_draft.is_(False), TaskTemplate.is_featured.is_(True)),
                ))
            for tpl in tplq.order_by(TaskTemplate.updated_at.desc()).limit(100).all():
                sc = _score_text_match(pq, entity_num_id=int(tpl.template_id), title=tpl.name or '', meta=f'{tpl.template_type or ""} {tpl.category or ""} шаблон', body=tpl.description or '')
                if sc > 0:
                    f_hits.append(_item(
                        entity_type='template',
                        entity_id=str(tpl.template_id),
                        category='files',
                        title=tpl.name,
                        subtitle=f'Шаблон · {tpl.template_type or ""}',
                        url=f'/templates/{tpl.template_id}',
                        icon='ph-stack',
                        badge='Шаблон',
                        score=sc,
                    ))

        # StudentWorkspaceFile
        wfq = StudentWorkspaceFile.query
        if not is_admin:
            allowed_uids = [int(user.id)]
            if pks:
                allowed_uids.extend(
                    int(r[0]) for r in _active_student_query(user)
                    .with_entities(Student.user_id)
                    .filter(Student.student_id.in_(pks), Student.user_id.isnot(None))
                    .all()
                    if r[0] is not None
                )
            wfq = wfq.filter(StudentWorkspaceFile.user_id.in_(list(set(allowed_uids))))
        for wf in wfq.order_by(StudentWorkspaceFile.updated_at.desc()).limit(100).all():
            fname = wf.original_filename or wf.current_filename or ''
            sc = _score_text_match(pq, entity_num_id=int(wf.id), title=fname, meta=f'{wf.context_type or ""} файл воркспейс хранилище')
            if sc > 0:
                f_hits.append(_item(
                    entity_type='workspace_file',
                    entity_id=str(wf.id),
                    category='files',
                    title=fname,
                    subtitle=f'Файл · {wf.context_type or "workspace"}',
                    url='/workspace/files' if is_teacher else '/storage',
                    icon='ph-file',
                    badge='Файл',
                    score=sc,
                    extra={'context_type': wf.context_type},
                ))

        f_hits.sort(key=lambda x: -x['score'])
        all_items.extend(f_hits[:limit_per_group])

    # 9. Notes (private teacher note items STRICTLY for owner/admin + family comments)
    if want('notes') and role != 'student':
        n_hits: list[dict[str, Any]] = []
        if is_teacher:
            niq = TeacherStudentNoteItem.query.options(joinedload(TeacherStudentNoteItem.student)).filter(
                TeacherStudentNoteItem.deleted_at.is_(None),
            )
            if not is_admin:
                niq = niq.filter(TeacherStudentNoteItem.teacher_id == int(user.id))
            if pks is not None:
                niq = niq.filter(TeacherStudentNoteItem.student_id.in_(pks)) if pks else niq.filter(False)
            for ni in niq.order_by(TeacherStudentNoteItem.updated_at.desc()).limit(120).all():
                if not ni.student or not ni.student.is_active:
                    continue
                st_name = ni.student.name or ''
                snippet = _strip_html(ni.body, 110)
                sc = _score_text_match(pq, entity_num_id=int(ni.id), title=snippet, meta=f'{st_name} заметка приватная досье', body=ni.body or '')
                if sc > 0:
                    n_hits.append(_item(
                        entity_type='note_item',
                        entity_id=f'item-{ni.id}',
                        category='notes',
                        title=snippet or f'Заметка #{ni.id}',
                        subtitle=f'Личная заметка · {st_name}',
                        url=f'/teacher/analytics?mode=custom&student_ids={ni.student_id}&tab=dossier',
                        icon='ph-lock-simple',
                        badge='Личное',
                        score=sc,
                    ))

        # FamilyLearningComment
        fcq = FamilyLearningComment.query.filter(FamilyLearningComment.revoked_at.is_(None))
        if not is_admin:
            if role == 'tutor':
                fcq = fcq.filter(FamilyLearningComment.author_id == int(user.id))
                if pks is not None:
                    fcq = fcq.filter(FamilyLearningComment.student_id.in_(pks)) if pks else fcq.filter(False)
            else:
                if pks:
                    fcq = fcq.filter(FamilyLearningComment.student_id.in_(pks))
                else:
                    fcq = fcq.filter(False)
        for fc in fcq.order_by(FamilyLearningComment.created_at.desc()).limit(100).all():
            st_obj = can_access_student_record(user, int(fc.student_id))
            if not st_obj:
                continue
            snippet = _strip_html(fc.body, 110)
            sc = _score_text_match(pq, entity_num_id=int(fc.id), title=snippet, meta=f'{st_obj.name or ""} комментарий семье', body=fc.body or '')
            if sc > 0:
                url = (
                    f'/teacher/analytics?mode=custom&student_ids={fc.student_id}&tab=dossier'
                    if is_teacher
                    else '/family/learning-comments'
                )
                n_hits.append(_item(
                    entity_type='family_comment',
                    entity_id=str(fc.id),
                    category='notes',
                    title=snippet or f'Комментарий #{fc.id}',
                    subtitle=f'Семье · {st_obj.name}',
                    url=url,
                    icon='ph-chat-circle-text',
                    badge='Семье',
                    score=sc,
                ))

        n_hits.sort(key=lambda x: -x['score'])
        all_items.extend(n_hits[:limit_per_group])

    # 10. CallRequests
    if want('requests') and role != 'student':
        rq = CallRequest.query.options(joinedload(CallRequest.student))
        if not is_admin:
            if pks:
                rq = rq.filter(CallRequest.student_id.in_(pks))
            else:
                rq = rq.filter(False)
        r_hits: list[dict[str, Any]] = []
        for req in rq.order_by(CallRequest.created_at.desc()).limit(80).all():
            if not req.student or not req.student.is_active:
                continue
            d_str = req.created_at.strftime('%d.%m.%Y') if req.created_at else ''
            d_tuple = (req.created_at.month, req.created_at.day, req.created_at.year) if req.created_at else None
            snippet = _strip_html(req.message or req.teacher_response or f'Обращение #{req.id}', 110)
            sc = _score_text_match(pq, entity_num_id=int(req.id), date_tuple=d_tuple, title=snippet, meta=f'{req.student.name or ""} обращение заявка созвон {req.status}', body=f'{req.message or ""} {req.teacher_response or ""}')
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
                    score=sc,
                ))
        r_hits.sort(key=lambda x: -x['score'])
        all_items.extend(r_hits[:limit_per_group])

    # Group + rank final payload
    all_items.sort(key=lambda x: (-x['score'], x['title'].lower()))
    groups: dict[str, list[dict[str, Any]]] = {}
    for it in all_items:
        groups.setdefault(it['category'], []).append(it)

    return {
        'success': True,
        'query': pq.raw,
        'category': cat,
        'categories': available_cats,
        'items': all_items[:total_limit],
        'groups': groups,
        'total': len(all_items),
        'is_empty_query': False,
    }


# ---------------------------------------------------------------------------
# Preview resolver for BooLinks hover cards & strict RBAC validation
# ---------------------------------------------------------------------------

def resolve_entity_preview(user: User | None, entity_type: str, entity_id: str) -> dict[str, Any] | None:
    """Return safe preview payload if user may access target entity, else None."""
    if not user or not getattr(user, 'is_active', False):
        return None
    et = str(entity_type or '').strip().lower()
    eid = str(entity_id or '').strip()
    if not et or not eid:
        return None
    is_teacher = is_teacher_like(user)

    if et == 'page':
        for p in get_role_pages(user):
            if p['id'] == eid:
                return {
                    'type': 'page', 'id': eid, 'title': p['title'], 'subtitle': 'Раздел платформы',
                    'status': 'Доступно', 'snippet': p['subtitle'], 'url': p['url'], 'icon': p['icon'],
                }
        return None

    if et == 'student' and eid.isdigit():
        st = can_access_student_record(user, int(eid))
        if not st:
            return None
        url = f'/teacher/students/{st.student_id}' if is_teacher else f'/student/{st.student_id}/analytics'
        return {
            'type': 'student', 'id': str(st.student_id), 'title': st.name,
            'subtitle': st.category or 'Ученик', 'status': 'Активен',
            'snippet': f'ID #{st.platform_id}' if st.platform_id else 'Профиль ученика',
            'url': url, 'icon': 'ph-user',
        }

    if et == 'group' and eid.isdigit():
        grp = can_access_group_record(user, int(eid))
        if not grp:
            return None
        return {
            'type': 'group', 'id': str(grp.group_id), 'title': grp.title,
            'subtitle': f'Группа · {grp.subject or grp.tag or ""}', 'status': grp.status or 'active',
            'snippet': _strip_html(grp.description, 140), 'url': f'/groups/{grp.group_id}', 'icon': 'ph-users-three',
        }

    if et == 'lesson' and eid.isdigit():
        lesson = can_access_lesson_record(user, int(eid))
        if not lesson:
            return None
        d_str = lesson.lesson_date.strftime('%d.%m.%Y %H:%M') if lesson.lesson_date else ''
        st_name = lesson.student.name if lesson.student else ''
        return {
            'type': 'lesson', 'id': str(lesson.lesson_id),
            'title': lesson.topic or f'Урок #{lesson.lesson_id}',
            'subtitle': ' · '.join(x for x in [st_name, d_str] if x),
            'status': _lesson_status_label(lesson.status),
            'snippet': _strip_html(lesson.homework or lesson.notes, 140),
            'url': f'/lesson/{lesson.lesson_id}/room', 'icon': 'ph-video-camera',
        }

    if et == 'assignment' and eid.isdigit():
        a = can_access_assignment_record(user, int(eid))
        if not a:
            return None
        dl = a.deadline.strftime('%d.%m.%Y') if a.deadline else ''
        url = f'/assignments/{a.assignment_id}'
        if not is_teacher:
            pks = get_scoped_student_pks(user) or []
            sub = Submission.query.filter(
                Submission.assignment_id == a.assignment_id,
                Submission.student_id.in_(pks),
                Submission.status != 'REVOKED',
            ).first() if pks else None
            if sub:
                url = f'/submissions/{sub.submission_id}'
        return {
            'type': 'assignment', 'id': str(a.assignment_id), 'title': a.title,
            'subtitle': ' · '.join(x for x in [_assignment_type_label(a.assignment_type), dl] if x),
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
        at = AssignmentTask.query.options(joinedload(AssignmentTask.task)).filter(
            AssignmentTask.assignment_id == a.assignment_id,
            AssignmentTask.assignment_task_id == int(at_part),
        ).first()
        if not at:
            return None
        t = at.task
        num_lbl = f'№{t.task_number}' if t and t.task_number else 'Задание'
        pks = get_scoped_student_pks(user)
        sub_q = Submission.query.filter(Submission.assignment_id == a.assignment_id, Submission.status != 'REVOKED')
        if pks is not None and not is_teacher:
            sub_q = sub_q.filter(Submission.student_id.in_(pks)) if pks else sub_q.filter(False)
        sub = sub_q.order_by(Submission.submission_id.asc()).first()
        url = (
            f'/task-workspace/?context_type=submission_task&context_id={sub.submission_id}&assignment_task_id={at.assignment_task_id}'
            if sub
            else f'/assignments/{a.assignment_id}?task={at.assignment_task_id}'
        )
        return {
            'type': 'assignment_task', 'id': eid,
            'title': f'{a.title} · {num_lbl}',
            'subtitle': f'task #{at.task_id}' if at.task_id else 'Задача в работе',
            'status': num_lbl,
            'snippet': _strip_html(t.content_html if t else '', 140),
            'url': url, 'icon': 'ph-file-text',
        }

    if et == 'task' and eid.isdigit():
        t = can_access_task_record(user, int(eid))
        if not t:
            return None
        num_lbl = f'№{t.task_number}' if t.task_number else 'Авторское'
        return {
            'type': 'task', 'id': str(t.task_id),
            'title': f'Задача #{t.task_id} · {num_lbl}',
            'subtitle': t.source_name or 'Банк задач',
            'status': num_lbl,
            'snippet': _strip_html(t.content_html, 140),
            'url': f'/task-generator/bank/{t.task_id}', 'icon': 'ph-file-code',
        }

    if et == 'analytics_matrix':
        parts = eid.split(':')
        if len(parts) < 3 or not parts[0].isdigit() or not parts[-1].isdigit():
            return None
        sid = int(parts[0])
        num = int(parts[-1])
        course_key = ':'.join(parts[1:-1])
        if not is_teacher:
            return None
        st = can_access_student_record(user, sid)
        if not st:
            return None
        # Compute quick accuracy for this task number across student's submissions
        rows = (
            db.session.query(Submission)
            .join(AssignmentTask, AssignmentTask.assignment_id == Submission.assignment_id)
            .join(Tasks, Tasks.task_id == AssignmentTask.task_id)
            .filter(Submission.student_id == sid, Tasks.task_number == num, Submission.status != 'REVOKED')
            .count()
        )
        return {
            'type': 'analytics_matrix', 'id': eid,
            'title': f'{st.name} · Аналитика №{num}',
            'subtitle': f'Матрица экзамена ({course_key})',
            'status': f'№{num}',
            'snippet': f'Связанных работ с этим номером: {rows}',
            'url': f'/teacher/analytics?mode=custom&student_ids={sid}&tab=matrix&open_matrix={course_key}:{num}',
            'icon': 'ph-hash',
        }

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
        return {
            'type': 'analytics_tab', 'id': eid,
            'title': f'{st.name} · {lbl}',
            'subtitle': 'Аналитический центр 360°',
            'status': lbl,
            'snippet': st.category or 'Показатели ученика',
            'url': f'/teacher/analytics?mode=custom&student_ids={st.student_id}{tab_q}',
            'icon': 'ph-chart-line-up',
        }

    if et == 'checkpoint' and eid.isdigit():
        cp = can_access_checkpoint_record(user, int(eid))
        if not cp:
            return None
        st_name = cp.student.name if cp.student else ''
        d_str = cp.created_at.strftime('%d.%m.%Y') if cp.created_at else ''
        url = f'/teacher/analytics?mode=custom&student_ids={cp.student_id}&tab=dossier' if is_teacher else f'/student/{cp.student_id}/diagnostics'
        return {
            'type': 'checkpoint', 'id': str(cp.checkpoint_id),
            'title': cp.title or 'Контрольная точка',
            'subtitle': ' · '.join(x for x in [st_name, d_str] if x),
            'status': cp.grade_text or (f'{cp.score_value}/{cp.max_score}' if cp.score_value is not None else 'Точка'),
            'snippet': _strip_html(cp.teacher_comment or cp.note, 140),
            'url': url, 'icon': 'ph-flag-checkered',
        }

    if et == 'theory' and eid.isdigit():
        blk = can_access_theory_record(user, int(eid))
        if not blk:
            return None
        c_title = blk.course.title if blk.course else ''
        return {
            'type': 'theory', 'id': str(blk.id),
            'title': blk.title or f'Теория по заданию №{blk.task_number}',
            'subtitle': ' · '.join(x for x in [c_title, f'№{blk.task_number}' if blk.task_number else ''] if x),
            'status': 'Теория',
            'snippet': _strip_html(blk.description or blk.content, 140),
            'url': f'/theory/topic/{blk.id}' + (f'?course_id={blk.course_id}' if blk.course_id else ''),
            'icon': 'ph-notebook',
        }

    if et == 'course' and eid.isdigit():
        cr = Course.query.filter(Course.id == int(eid), Course.is_active.is_(True)).first()
        if not cr:
            return None
        return {
            'type': 'course', 'id': str(cr.id), 'title': cr.title,
            'subtitle': cr.slug or 'Курс', 'status': 'Курс',
            'snippet': 'Учебная программа платформы',
            'url': f'/courses/{cr.id}' if is_teacher else '/theory',
            'icon': 'ph-graduation-cap',
        }

    if et in {'library_material', 'storage_file'} and eid.isdigit():
        mat = can_access_library_material_record(user, int(eid))
        if not mat:
            return None
        url = f'/materials/download/{mat.id}' if mat.filename else ('/library' if is_teacher else '/storage')
        return {
            'type': et, 'id': str(mat.id),
            'title': mat.title or mat.original_filename or f'Материал #{mat.id}',
            'subtitle': mat.original_filename or mat.category or 'Материал',
            'status': (mat.file_extension or 'файл').upper(),
            'snippet': _strip_html(mat.description or mat.tags, 140),
            'url': url, 'icon': 'ph-folder-open',
        }

    if et == 'material_asset' and eid.isdigit():
        asset = can_access_material_asset_record(user, int(eid))
        if not asset:
            return None
        return {
            'type': 'material_asset', 'id': str(asset.asset_id),
            'title': asset.title, 'subtitle': asset.file_name or 'Библиотека',
            'status': asset.visibility,
            'snippet': _strip_html(asset.description, 140),
            'url': asset.file_url or '/library/materials', 'icon': 'ph-paperclip',
        }

    if et == 'workspace_file' and eid.isdigit():
        wf = can_access_workspace_file_record(user, int(eid))
        if not wf:
            return None
        return {
            'type': 'workspace_file', 'id': str(wf.id),
            'title': wf.original_filename or wf.current_filename,
            'subtitle': f'Файл · {wf.context_type}',
            'status': 'Файл',
            'snippet': f'Размер: {wf.file_size or 0} Б',
            'url': '/workspace/files' if is_teacher else '/storage', 'icon': 'ph-file',
        }

    if et == 'note_item':
        found = can_access_note_item_record(user, eid)
        if not found:
            return None
        kind, obj, sid = found
        body = obj.body if kind == 'item' else obj.notes
        st = db.session.get(Student, sid)
        return {
            'type': 'note_item', 'id': eid,
            'title': _strip_html(body, 80) or 'Личная заметка',
            'subtitle': f'Приватная заметка · {st.name if st else ""}',
            'status': 'Личное',
            'snippet': _strip_html(body, 160),
            'url': f'/teacher/analytics?mode=custom&student_ids={sid}&tab=dossier',
            'icon': 'ph-lock-simple',
        }

    if et == 'family_comment' and eid.isdigit():
        fc = can_access_family_comment_record(user, int(eid))
        if not fc:
            return None
        st = db.session.get(Student, fc.student_id)
        url = f'/teacher/analytics?mode=custom&student_ids={fc.student_id}&tab=dossier' if is_teacher else '/family/learning-comments'
        return {
            'type': 'family_comment', 'id': str(fc.id),
            'title': _strip_html(fc.body, 80) or 'Комментарий семье',
            'subtitle': f'Комментарий семье · {st.name if st else ""}',
            'status': 'Семье',
            'snippet': _strip_html(fc.body, 160),
            'url': url, 'icon': 'ph-chat-circle-text',
        }

    if et == 'call_request' and eid.isdigit():
        req = can_access_call_request_record(user, int(eid))
        if not req:
            return None
        st = req.student
        return {
            'type': 'call_request', 'id': str(req.id),
            'title': _strip_html(req.message, 80) or f'Обращение #{req.id}',
            'subtitle': f'Обращение · {st.name if st else ""}',
            'status': req.status,
            'snippet': _strip_html(req.teacher_response or req.message, 150),
            'url': f'/requests?highlight={req.id}', 'icon': 'ph-tray',
        }

    if et == 'template' and eid.isdigit():
        tpl = can_access_template_record(user, int(eid))
        if not tpl:
            return None
        return {
            'type': 'template', 'id': str(tpl.template_id),
            'title': tpl.name, 'subtitle': f'Шаблон · {tpl.template_type}',
            'status': 'Шаблон',
            'snippet': _strip_html(tpl.description, 140),
            'url': f'/templates/{tpl.template_id}', 'icon': 'ph-stack',
        }

    return None
