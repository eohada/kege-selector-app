"""
Маршруты и API кабинета родителя (BooStudy v3.44.1).
- Единый расчёт effective_lessons_balance (подписка + разовый баланс)
- Честные статусы уроков (без ложного «Идёт сейчас» из прошлого и без «Опоздание» на пропусках)
- 5 цельных разделов: Обзор, Расписание и уроки, Домашние задания, Успеваемость (4 вкладки), Финансы
- API: выбор ребёнка, запросы переноса, связь/созвон с преподавателем (CallRequest), матрица уведомлений
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from flask import abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from app.auth.rbac_utils import get_active_role, require_parent
from app.models import (
    Assignment,
    AssignmentTask,
    BalanceTransaction,
    CallRequest,
    FamilyTie,
    GradebookEntry,
    LearningTrajectory,
    Lesson,
    LessonOutcome,
    LessonRescheduleRequest,
    Student,
    StudentSkill,
    Submission,
    Tasks,
    User,
    UserMastery,
    UserNotificationPreference,
    UserProfile,
    UserSubscription,
    UserTaskMMR,
    db,
)
from app.parents import parents_bp
from app.students.stats_service import StatsService
from app.utils.relationship_scope import (
    can_user_access_student,
    get_confirmed_family_ties_for_parent,
    get_family_ties_for_parent,
    parent_can_access_area,
)
from core.db_models import moscow_now, utc_now

logger = logging.getLogger(__name__)

PARENT_NOTIFICATION_EVENTS: tuple[tuple[str, str, str, str], ...] = (
    ('lesson_reminder', 'Напоминания о начале уроков', 'Уведомление перед стартом занятия ребёнка', 'schedule'),
    ('lesson_scheduled', 'Изменения в расписании', 'Назначение, перенос или отмена урока', 'schedule'),
    ('homework_checked', 'Проверка домашних заданий', 'Когда преподаватель выставит оценку или проверит работу', 'homework'),
    ('homework_returned', 'Возврат ДЗ на доработку', 'Если преподаватель попросил доработать задание', 'homework'),
    ('family_learning_comment', 'Комментарии преподавателя', 'Публичные заметки и обратная связь для семьи', 'finance'),
    ('low_lessons', 'Низкий баланс занятий', 'Предупреждение, когда остаётся 2 и меньше уроков', 'finance'),
    ('subscription_expiring', 'Окончание подписки / пакета', 'Напоминание о скором завершении срока пакета', 'finance'),
    ('daily_digest', 'Ежедневная сводка', 'Краткий дайджест уроков и дедлайнов за день', 'schedule'),
)


def format_quiet_hour_str(value) -> str:
    """Format DB Integer hour (0..23) or 'HH:MM' string as 'HH:MM' for <input type='time'> and API."""
    if value is None or value == '':
        return ''
    if isinstance(value, bool):
        return ''
    if isinstance(value, int):
        if 0 <= value <= 23:
            return f'{value:02d}:00'
        return ''
    txt = str(value).strip()
    if not txt:
        return ''
    if ':' in txt:
        hh_str, mm_str = txt.split(':', 1)
        try:
            hh, mm = int(hh_str), int(mm_str[:2])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                return f'{hh:02d}:{mm:02d}'
        except ValueError:
            return ''
        return ''
    try:
        hh = int(txt)
        return f'{hh:02d}:00' if 0 <= hh <= 23 else ''
    except ValueError:
        return ''


def parse_quiet_hour_int(value) -> int | None:
    """Parse 'HH:MM' string or int into DB Integer hour (0..23) safe for PostgreSQL."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= 23 else None
    txt = str(value).strip()
    if not txt:
        return None
    hh_part = txt.split(':', 1)[0]
    try:
        hh = int(hh_part)
        return hh if 0 <= hh <= 23 else None
    except ValueError:
        return None


def _resolve_student_for_user(student_user: User | None) -> Student | None:
    if not student_user:
        return None
    return Student.query.filter_by(user_id=student_user.id).first()


def _clean_display_name(raw: str | None) -> str:
    txt = (raw or '').strip()
    if not txt:
        return ''
    if txt.isupper() and ('_' in txt or len(txt) > 5):
        return txt.replace('_', ' ').title()
    return txt


def _child_display_name(student_user: User | None, student: Student | None = None) -> str:
    if student_user and getattr(student_user, 'profile', None):
        fn = (student_user.profile.first_name or '').strip()
        ln = (student_user.profile.last_name or '').strip()
        if fn or ln:
            return f'{fn} {ln}'.strip()
    if student and (student.name or '').strip():
        return _clean_display_name(student.name)
    if student_user:
        return _clean_display_name(getattr(student_user, 'full_name', None) or student_user.username) or f'Ученик #{student_user.id}'
    return 'Ученик'


def compute_effective_balance(student: Student | None, student_user_id: int | None) -> dict:
    """Unified honest balance calculation combining active UserSubscription + Student.lessons_balance."""
    manual_balance = int(student.lessons_balance or 0) if student else 0
    active_subs: list[UserSubscription] = []
    if student_user_id:
        try:
            active_subs = (
                UserSubscription.query
                .options(joinedload(UserSubscription.plan))
                .filter(
                    UserSubscription.user_id == int(student_user_id),
                    func.lower(func.coalesce(UserSubscription.status, '')) == 'active',
                )
                .order_by(UserSubscription.ends_at.desc().nullslast(), UserSubscription.subscription_id.desc())
                .all()
            )
        except Exception:
            db.session.rollback()
            active_subs = []

    active_sub = active_subs[0] if active_subs else None
    is_unlimited = any(s.lessons_remaining is None for s in active_subs)
    sub_remaining = sum(int(s.lessons_remaining) for s in active_subs if s.lessons_remaining is not None)

    if is_unlimited:
        effective = sub_remaining + max(0, manual_balance)
        low_balance = False
    elif active_subs:
        effective = sub_remaining + max(0, manual_balance)
        low_balance = effective <= 2
    else:
        effective = manual_balance
        low_balance = effective <= 2

    plan_title = None
    if active_sub:
        plan_title = (active_sub.plan.title if active_sub.plan and active_sub.plan.title else 'Активный пакет')

    if is_unlimited:
        source_label = f'Пакет «{plan_title}» (безлимит)'
    elif active_subs and sub_remaining > 0 and manual_balance > 0:
        source_label = f'Пакет «{plan_title}»: {sub_remaining} + разовые: {manual_balance}'
    elif active_subs and sub_remaining > 0:
        source_label = f'По пакету «{plan_title}»'
    elif active_subs:
        source_label = f'Пакет «{plan_title}»'
    else:
        source_label = 'Поурочный баланс'

    return {
        'effective_balance': effective,
        'manual_balance': manual_balance,
        'sub_remaining': sub_remaining,
        'is_unlimited': is_unlimited,
        'active_sub': active_sub,
        'plan_title': plan_title,
        'ends_at': active_sub.ends_at if active_sub else None,
        'source_label': source_label,
        'low_balance': low_balance,
    }


def is_lesson_truly_live(lesson: Lesson | None, now_dt: datetime) -> bool:
    """True strictly when lesson is currently active (never for past/completed/cancelled/missed)."""
    if not lesson:
        return False
    st = (lesson.status or '').lower()
    if st in {'completed', 'cancelled', 'missed'}:
        return False
    ld = lesson.lesson_date
    if ld and getattr(ld, 'tzinfo', None):
        ld = ld.replace(tzinfo=None)
    dur = int(lesson.duration or 60)
    if st == 'in_progress':
        if not ld:
            return True
        return (ld - timedelta(minutes=15)) <= now_dt <= (ld + timedelta(minutes=max(dur, 60) + 60))
    if st in {'planned', 'scheduled'} and ld:
        return ld <= now_dt <= (ld + timedelta(minutes=dur))
    return False


def classify_lesson_badge(lesson: Lesson, now_dt: datetime) -> dict:
    """Mutually exclusive attendance/lesson status badge (never 'Опоздание' on missed/cancelled)."""
    st = (lesson.status or '').lower()
    if is_lesson_truly_live(lesson, now_dt):
        return {'key': 'live', 'label': 'Идёт сейчас', 'tone': 'live'}
    if st == 'completed':
        if getattr(lesson, 'student_late', False):
            return {'key': 'late', 'label': 'Опоздание', 'tone': 'warning'}
        return {'key': 'completed', 'label': 'Проведён', 'tone': 'success'}
    if st == 'missed':
        return {'key': 'missed', 'label': 'Пропуск', 'tone': 'danger'}
    if st == 'cancelled':
        return {'key': 'cancelled', 'label': 'Отменён', 'tone': 'muted'}
    if st in {'planned', 'scheduled', 'in_progress'}:
        ld = lesson.lesson_date.replace(tzinfo=None) if lesson.lesson_date and getattr(lesson.lesson_date, 'tzinfo', None) else lesson.lesson_date
        if ld and ld < (now_dt - timedelta(minutes=15)):
            return {'key': 'past_unmarked', 'label': 'Завершён', 'tone': 'muted'}
        return {'key': 'planned', 'label': 'Запланирован', 'tone': 'info'}
    return {'key': 'other', 'label': 'Занятие', 'tone': 'muted'}


def get_honest_upcoming_lessons(student_id: int, now_dt: datetime, limit: int = 10) -> list[Lesson]:
    """Return ONLY genuinely upcoming or currently-live lessons (never missed/cancelled/completed or past)."""
    cutoff = now_dt - timedelta(minutes=15)
    candidates = (
        Lesson.query
        .filter(
            Lesson.student_id == student_id,
            Lesson.status.in_(['planned', 'scheduled', 'in_progress']),
            Lesson.lesson_date.isnot(None),
            Lesson.lesson_date >= (now_dt - timedelta(hours=3)),
        )
        .order_by(Lesson.lesson_date.asc())
        .limit(limit * 2)
        .all()
    )
    result = []
    for l in candidates:
        ld = l.lesson_date.replace(tzinfo=None) if getattr(l.lesson_date, 'tzinfo', None) else l.lesson_date
        if is_lesson_truly_live(l, now_dt) or (ld and ld >= cutoff and (l.status or '').lower() in {'planned', 'scheduled'}):
            result.append(l)
        if len(result) >= limit:
            break
    return result


def build_parent_children_context(parent_user: User, requested_student_id: int | None = None) -> dict:
    """Resolve confirmed children list + active selected child (synced with UserProfile)."""
    ties = get_confirmed_family_ties_for_parent(parent_user.id)
    children_ctx: list[dict] = []
    for tie in ties:
        st_user = db.session.get(User, tie.student_id)
        if not st_user:
            continue
        st = _resolve_student_for_user(st_user)
        level = (tie.access_level or 'full').strip().lower()
        bal = compute_effective_balance(st, st_user.id)
        children_ctx.append({
            'tie': tie,
            'access_level': level,
            'can_learning': level == 'full',
            'can_schedule': level in {'full', 'schedule_only'},
            'can_finance': level in {'full', 'financial_only'},
            'user': st_user,
            'user_id': st_user.id,
            'student': st,
            'student_id': st.student_id if st else None,
            'name': _child_display_name(st_user, st),
            'avatar_url': getattr(st_user, 'avatar_url', None),
            'category': (st.category if (st and st.category) else 'Информатика КЕГЭ'),
            'lessons_balance': bal['effective_balance'],
            'balance_info': bal,
        })

    if not children_ctx:
        return {'children': [], 'selected': None, 'selected_user_id': None}

    profile = UserProfile.query.filter_by(user_id=parent_user.id).first()
    saved_child_id = getattr(profile, 'telegram_selected_child_id', None) if profile else None

    selected = None
    if requested_student_id:
        selected = next(
            (c for c in children_ctx if c['user_id'] == requested_student_id or c['student_id'] == requested_student_id),
            None,
        )
        if selected and profile and profile.telegram_selected_child_id != selected['user_id']:
            try:
                profile.telegram_selected_child_id = selected['user_id']
                db.session.commit()
            except Exception:
                db.session.rollback()
    if not selected and saved_child_id:
        selected = next((c for c in children_ctx if c['user_id'] == saved_child_id or c['student_id'] == saved_child_id), None)
    if not selected:
        selected = children_ctx[0]

    for c in children_ctx:
        c['is_selected'] = (c['user_id'] == selected['user_id'])

    return {
        'children': children_ctx,
        'selected': selected,
        'selected_user_id': selected['user_id'],
    }


@parents_bp.route('/parent/dashboard')
@require_parent
def parent_dashboard():
    """Legacy entrypoint: cleanly redirect to canonical V2 /parents/dashboard."""
    sid = request.args.get('student_id', type=int)
    if sid:
        return redirect(url_for('main.parents_dashboard', student_id=sid), code=302)
    return redirect(url_for('main.parents_dashboard'), code=302)


@parents_bp.route('/assignments', methods=['GET'])
@login_required
def parents_assignments():
    """Parent-native 2-column master-detail view of child's homework (read-only)."""
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        abort(403)

    requested_sid = request.args.get('student_id', type=int)
    ctx = build_parent_children_context(current_user, requested_sid)
    selected = ctx['selected']

    if selected and current_user.is_parent() and not selected['can_learning']:
        abort(403)

    now_dt = moscow_now().replace(tzinfo=None)
    items: list[dict] = []
    counts = {'all': 0, 'in_progress': 0, 'overdue': 0, 'under_review': 0, 'graded': 0}

    if selected and selected['student']:
        st = selected['student']
        subs = (
            Submission.query
            .join(Assignment, Assignment.assignment_id == Submission.assignment_id)
            .options(
                joinedload(Submission.assignment).joinedload(Assignment.tasks).joinedload(AssignmentTask.task),
                joinedload(Submission.answers),
            )
            .filter(
                Submission.student_id == st.student_id,
                Assignment.is_active == True,  # noqa: E712
                func.upper(func.coalesce(Submission.status, '')) != 'REVOKED',
            )
            .order_by(Submission.assigned_at.desc())
            .all()
        )
        for sub in subs:
            assign = sub.assignment
            if not assign:
                continue
            st_up = (sub.status or 'ASSIGNED').upper()
            dl = assign.deadline
            dl_naive = dl.replace(tzinfo=None) if dl and getattr(dl, 'tzinfo', None) else dl
            is_overdue = bool(dl_naive and dl_naive < now_dt and st_up in {'ASSIGNED', 'IN_PROGRESS', 'RETURNED', 'NEEDS_REVISION'})

            if st_up == 'GRADED':
                filter_key, status_label, tone = 'graded', 'Проверено', 'success'
            elif st_up in {'SUBMITTED', 'NEEDS_MANUAL_REVIEW'}:
                filter_key, status_label, tone = 'under_review', 'На проверке', 'info'
            elif is_overdue:
                filter_key, status_label, tone = 'overdue', 'Просрочено', 'danger'
            elif st_up in {'RETURNED', 'NEEDS_REVISION'}:
                filter_key, status_label, tone = 'in_progress', 'На доработке', 'warning'
            elif st_up == 'IN_PROGRESS':
                filter_key, status_label, tone = 'in_progress', 'В работе', 'info'
            else:
                filter_key, status_label, tone = 'in_progress', 'Назначено', 'muted'

            counts['all'] += 1
            counts[filter_key] = counts.get(filter_key, 0) + 1

            answers_by_at = {a.assignment_task_id: a for a in (sub.answers or [])}
            ordered_tasks = sorted(assign.tasks or [], key=lambda t: (t.order_index or 0, t.assignment_task_id))
            tasks_payload = []
            done_cnt = 0
            for idx, at in enumerate(ordered_tasks, start=1):
                ans = answers_by_at.get(at.assignment_task_id)
                has_answer = bool(ans and ((ans.value or '').strip() or (ans.student_code or '').strip() or ans.is_correct is not None))
                if has_answer:
                    done_cnt += 1
                if ans and ans.is_correct is True:
                    t_label, t_tone = 'Верно', 'success'
                elif ans and ans.is_correct is False:
                    t_label, t_tone = 'Ошибка', 'danger'
                elif has_answer:
                    t_label, t_tone = 'Отвечено', 'info'
                else:
                    t_label, t_tone = 'Не выполнено', 'muted'
                raw_tn = at.task.task_number if at.task else None
                try:
                    task_num = int(raw_tn) if raw_tn is not None and not isinstance(raw_tn, bool) and int(raw_tn) > 0 else None
                except (TypeError, ValueError):
                    task_num = None
                tasks_payload.append({
                    'index': idx,
                    'task_number': task_num,
                    'label': f'Задание №{task_num}' if task_num is not None else 'Задание без номера',
                    'status_label': t_label,
                    'tone': t_tone,
                    'score': ans.score if ans and ans.score is not None else None,
                    'max_score': at.max_score,
                })

            total_t = len(ordered_tasks)
            pct = int(round((done_cnt / total_t) * 100)) if total_t > 0 else (100 if st_up == 'GRADED' else 0)
            score_str = None
            if sub.total_score is not None:
                score_str = f'{sub.total_score}/{sub.max_score}' if sub.max_score else str(sub.total_score)

            if st_up == 'GRADED':
                result_label, result_tone = (score_str or 'Проверено'), 'success'
            elif st_up in {'SUBMITTED', 'NEEDS_MANUAL_REVIEW'}:
                result_label, result_tone = 'Ожидает проверки', 'info'
            elif is_overdue:
                result_label, result_tone = 'Не сдано', 'danger'
            elif st_up in {'RETURNED', 'NEEDS_REVISION'}:
                result_label, result_tone = 'На доработке', 'warning'
            elif st_up == 'IN_PROGRESS':
                result_label, result_tone = 'В работе', 'info'
            else:
                result_label, result_tone = 'Не сдано', 'muted'

            items.append({
                'submission_id': sub.submission_id,
                'title': assign.title or f'Работа #{sub.submission_id}',
                'assignment_type': assign.assignment_type or 'homework',
                'status_key': filter_key,
                'status_label': status_label,
                'tone': tone,
                'is_overdue': is_overdue,
                'deadline_str': dl_naive.strftime('%d.%m.%Y %H:%M') if dl_naive else 'Без дедлайна',
                'submitted_str': sub.submitted_at.strftime('%d.%m.%Y %H:%M') if sub.submitted_at else None,
                'graded_str': sub.graded_at.strftime('%d.%m.%Y %H:%M') if sub.graded_at else None,
                'score_str': score_str,
                'result_label': result_label,
                'result_tone': result_tone,
                'percentage': round(sub.percentage) if sub.percentage is not None else None,
                'done_tasks': done_cnt,
                'total_tasks': total_t,
                'progress_pct': pct,
                'teacher_feedback': (sub.teacher_feedback or '').strip(),
                'tasks': tasks_payload,
                'view_url': url_for('assignments.submission_view', submission_id=sub.submission_id),
            })

    selected_sub_id = request.args.get('selected', type=int)
    return render_template(
        'sandbox/parents_assignments.html',
        parent_children=ctx['children'],
        selected_child=selected,
        items=items,
        items_json=json.dumps(items, ensure_ascii=False),
        counts=counts,
        selected_sub_id=selected_sub_id,
    )


@parents_bp.route('/finances', methods=['GET'])
@login_required
def parents_finances():
    """Финансы и история баланса занятий выбранного ребёнка."""
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        abort(403)

    requested_sid = request.args.get('student_id', type=int)
    ctx = build_parent_children_context(current_user, requested_sid)
    selected = ctx['selected']

    if selected and current_user.is_parent() and not selected['can_finance']:
        abort(403)

    transactions = []
    subscriptions = []
    balance_info = selected['balance_info'] if selected else compute_effective_balance(None, None)
    mentor = None
    finance_children = [c for c in ctx['children'] if c['can_finance']]
    total_balance = sum(c['lessons_balance'] for c in finance_children)
    month_completed_count = 0
    upcoming_lessons_count = 0
    estimated_weeks_left = None
    now_dt = moscow_now().replace(tzinfo=None)

    if selected and selected['student']:
        st = selected['student']
        st_user = selected['user']
        try:
            transactions = (
                BalanceTransaction.query
                .options(joinedload(BalanceTransaction.lesson))
                .filter_by(student_id=st.student_id)
                .order_by(BalanceTransaction.created_at.desc(), BalanceTransaction.id.desc())
                .limit(100)
                .all()
            )
        except Exception as exc:
            logger.warning('Could not load BalanceTransaction list: %s', exc)
            db.session.rollback()
            transactions = []

        try:
            subscriptions = (
                UserSubscription.query
                .options(joinedload(UserSubscription.plan))
                .filter_by(user_id=st_user.id)
                .order_by(UserSubscription.started_at.desc().nullslast())
                .all()
            )
        except Exception as exc:
            logger.warning('Could not load UserSubscription list: %s', exc)
            db.session.rollback()

        try:
            month_start = now_dt.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            month_completed_count = Lesson.query.filter(
                Lesson.student_id == st.student_id,
                Lesson.status == 'completed',
                Lesson.lesson_date.isnot(None),
                Lesson.lesson_date >= month_start,
            ).count()
            upcoming_lessons_count = len(get_honest_upcoming_lessons(st.student_id, now_dt, limit=20))
            if not balance_info['is_unlimited'] and balance_info['effective_balance'] > 0:
                last_30d = now_dt - timedelta(days=30)
                recent_done = Lesson.query.filter(
                    Lesson.student_id == st.student_id,
                    Lesson.status == 'completed',
                    Lesson.lesson_date.isnot(None),
                    Lesson.lesson_date >= last_30d,
                ).count()
                pace_per_week = max(1.0, recent_done / 4.0) if recent_done > 0 else 1.0
                estimated_weeks_left = max(1, int(round(balance_info['effective_balance'] / pace_per_week)))
        except Exception:
            db.session.rollback()

        mentor_id = getattr(st, 'mentor_id', None) or getattr(st, 'teacher_id', None)
        if mentor_id:
            mentor = db.session.get(User, mentor_id)

    return render_template(
        'sandbox/parents_finances.html',
        parent_children=ctx['children'],
        finance_children=finance_children,
        selected_child=selected,
        balance_info=balance_info,
        active_sub=balance_info['active_sub'],
        total_balance=total_balance,
        transactions=transactions,
        subscriptions=subscriptions,
        mentor=mentor,
        month_completed_count=month_completed_count,
        upcoming_lessons_count=upcoming_lessons_count,
        estimated_weeks_left=estimated_weeks_left,
    )


@parents_bp.route('/progress', methods=['GET'])
@login_required
def parents_progress():
    """Единый центр успеваемости родителя с 4 вкладками: Сводка, Темы и навыки, Журнал оценок, Комментарии."""
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        abort(403)

    requested_sid = request.args.get('student_id', type=int)
    active_tab = (request.args.get('tab') or 'summary').strip().lower()
    if active_tab not in {'summary', 'skills', 'gradebook', 'comments'}:
        active_tab = 'summary'

    ctx = build_parent_children_context(current_user, requested_sid)
    selected = ctx['selected']

    if selected and current_user.is_parent() and not selected['can_learning']:
        abort(403)

    metrics = {}
    problem_topics = []
    gradebook_entries = []
    trajectories = []
    skills_grid = []
    score_series = []
    family_comments = []
    attendance_stats = {'completed': 0, 'late': 0, 'missed': 0, 'total': 0}
    hw_on_time_pct = None
    target_score = None
    forecast_score = None

    if selected and selected['student']:
        st = selected['student']
        st_user = selected['user']
        target_score = st.target_score

        try:
            stats = StatsService(st.student_id)
            metrics = stats.get_summary_metrics() or {}
            problem_topics = stats.get_problem_topics(threshold=60) or []
        except Exception as exc:
            logger.warning('StatsService failed in parents_progress: %s', exc)
            db.session.rollback()

        try:
            gradebook_entries = (
                GradebookEntry.query
                .filter_by(student_id=st.student_id)
                .order_by(GradebookEntry.created_at.desc())
                .limit(60)
                .all()
            )
            for g in reversed(gradebook_entries[-12:]):
                if g.score is not None and g.max_score and g.max_score > 0:
                    score_series.append({
                        'label': g.created_at.strftime('%d.%m') if g.created_at else '',
                        'title': g.title or g.kind or 'Работа',
                        'pct': int(round((float(g.score) / float(g.max_score)) * 100)),
                    })
        except Exception:
            db.session.rollback()

        # Attendance summary
        try:
            all_l = Lesson.query.filter_by(student_id=st.student_id).all()
            for l in all_l:
                st_l = (l.status or '').lower()
                if st_l == 'completed':
                    if getattr(l, 'student_late', False):
                        attendance_stats['late'] += 1
                    else:
                        attendance_stats['completed'] += 1
                elif st_l == 'missed':
                    attendance_stats['missed'] += 1
            attendance_stats['total'] = attendance_stats['completed'] + attendance_stats['late'] + attendance_stats['missed']
        except Exception:
            db.session.rollback()

        # HW on-time % & fallback score series from graded submissions
        try:
            subs = (
                Submission.query
                .join(Assignment, Assignment.assignment_id == Submission.assignment_id)
                .filter(
                    Submission.student_id == st.student_id,
                    Assignment.is_active == True,  # noqa: E712
                    Submission.status.in_(['SUBMITTED', 'GRADED', 'NEEDS_MANUAL_REVIEW']),
                )
                .order_by(Submission.graded_at.asc().nullslast(), Submission.submitted_at.asc().nullslast())
                .all()
            )
            if subs:
                on_time = sum(1 for s in subs if not getattr(s, 'is_late', False))
                hw_on_time_pct = int(round((on_time / len(subs)) * 100))
            if len(score_series) < 2:
                for s in subs[-12:]:
                    if s.percentage is not None:
                        dt_s = s.graded_at or s.submitted_at or s.assigned_at
                        score_series.append({
                            'label': dt_s.strftime('%d.%m') if dt_s else '',
                            'title': s.assignment.title if s.assignment else 'ДЗ',
                            'pct': int(round(float(s.percentage))),
                        })
        except Exception:
            db.session.rollback()

        # Trajectories & forecast
        try:
            trajectories = (
                LearningTrajectory.query
                .filter_by(student_id=st.student_id, status='active')
                .order_by(LearningTrajectory.updated_at.desc())
                .all()
            )
            if trajectories and trajectories[0].current_forecast is not None:
                forecast_score = trajectories[0].current_forecast
            if not target_score and trajectories and trajectories[0].target_score:
                target_score = trajectories[0].target_score
        except Exception:
            db.session.rollback()

        # Skills / Topics grid from UserTaskMMR + UserMastery + StudentSkill
        try:
            mmr_rows = UserTaskMMR.query.filter_by(user_id=st_user.id).order_by(UserTaskMMR.task_type.asc()).all()
            for r in mmr_rows:
                pct_val = max(0, min(100, int(round((float(r.mmr or 1000) - 800) / 6.0))))
                status = 'mastered' if pct_val >= 75 else ('progress' if pct_val >= 45 else 'attention')
                skills_grid.append({
                    'title': f'Задание №{r.task_type}',
                    'subtitle': f'Решено задач: {r.solved_count or 0}',
                    'pct': pct_val,
                    'status': status,
                    'status_label': 'Освоено' if status == 'mastered' else ('В процессе' if status == 'progress' else 'Требует внимания'),
                })
        except Exception:
            db.session.rollback()

        if not skills_grid:
            try:
                sk_rows = StudentSkill.query.filter_by(student_id=st.student_id).limit(24).all()
                for idx, sk in enumerate(sk_rows, start=1):
                    pct_val = int(sk.mastery_percent or 0)
                    status = 'mastered' if pct_val >= 75 else ('progress' if pct_val >= 45 else 'attention')
                    skills_grid.append({
                        'title': f'Навык #{sk.skill_id or idx}',
                        'subtitle': f'ДЗ: {sk.homework_done or 0}/{sk.homework_total or 0}',
                        'pct': pct_val,
                        'status': status,
                        'status_label': 'Освоено' if status == 'mastered' else ('В процессе' if status == 'progress' else 'Требует внимания'),
                    })
            except Exception:
                db.session.rollback()

        if not skills_grid and problem_topics:
            for pt in problem_topics:
                pct_val = int(round(float(pt.get('avg_percent') or 0)))
                status = 'mastered' if pct_val >= 75 else ('progress' if pct_val >= 45 else 'attention')
                skills_grid.append({
                    'title': pt.get('name') or pt.get('topic') or 'Тема',
                    'subtitle': 'По результатам проверок',
                    'pct': pct_val,
                    'status': status,
                    'status_label': 'Освоено' if status == 'mastered' else ('В процессе' if status == 'progress' else 'Требует внимания'),
                })

        # Family comments
        try:
            from app.family_comments import FamilyLearningComment, _record as _flc_record
            flc_rows = (
                FamilyLearningComment.query
                .filter(
                    FamilyLearningComment.student_id == st.student_id,
                    FamilyLearningComment.revoked_at.is_(None),
                )
                .order_by(FamilyLearningComment.created_at.desc())
                .limit(30)
                .all()
            )
            family_comments = [_flc_record(r) for r in flc_rows]
        except Exception:
            db.session.rollback()

    distinct_trend_dates = {pt.get('label') for pt in score_series if pt.get('label')}
    has_trend_chart = len(score_series) >= 2 and len(distinct_trend_dates) >= 2
    strong_topics = sorted([s for s in skills_grid if s['pct'] >= 70], key=lambda x: -x['pct'])[:4]
    weak_topics = sorted([s for s in skills_grid if s['pct'] < 70], key=lambda x: x['pct'])[:4]

    return render_template(
        'sandbox/parents_progress.html',
        parent_children=ctx['children'],
        selected_child=selected,
        active_tab=active_tab,
        metrics=metrics,
        problem_topics=problem_topics,
        gradebook_entries=gradebook_entries,
        trajectories=trajectories,
        skills_grid=skills_grid,
        score_series=score_series,
        has_trend_chart=has_trend_chart,
        strong_topics=strong_topics,
        weak_topics=weak_topics,
        family_comments=family_comments,
        attendance_stats=attendance_stats,
        hw_on_time_pct=hw_on_time_pct,
        target_score=target_score,
        forecast_score=forecast_score,
    )


@parents_bp.route('/api/parent/children', methods=['GET'])
@require_parent
def api_parent_children():
    """API: Список детей родителя"""
    try:
        family_ties = get_family_ties_for_parent(current_user.id, include_pending=True)
        children_data = []
        for tie in family_ties:
            student_user = db.session.get(User, tie.student_id)
            if not student_user:
                continue
            student = _resolve_student_for_user(student_user)
            bal = compute_effective_balance(student, student_user.id)
            children_data.append({
                'user_id': student_user.id,
                'username': student_user.username,
                'student_id': student.student_id if student else None,
                'student_name': _child_display_name(student_user, student),
                'access_level': (tie.access_level or 'full').strip().lower(),
                'effective_balance': bal['effective_balance'],
                'confirmed': bool(tie.is_confirmed),
            })
        return jsonify({'success': True, 'children': children_data}), 200
    except Exception as e:
        logger.error(f"Error in api_parent_children: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'Внутренняя ошибка сервера'}), 500


@parents_bp.route('/api/select-child', methods=['POST'])
@require_parent
def api_parent_select_child():
    """Сохранить выбранного ребёнка родителя в UserProfile.telegram_selected_child_id."""
    data = request.get_json(silent=True) or request.form or {}
    raw_id = data.get('student_id') or data.get('child_user_id')
    try:
        target_id = int(raw_id)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Некорректный ID ученика'}), 400

    ctx = build_parent_children_context(current_user, requested_student_id=target_id)
    sel = ctx['selected']
    if not sel or (sel['user_id'] != target_id and sel['student_id'] != target_id):
        return jsonify({'success': False, 'error': 'Ученик не найден среди привязанных детей'}), 403

    profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    if not profile:
        profile = UserProfile(user_id=current_user.id)
        db.session.add(profile)
    profile.telegram_selected_child_id = sel['user_id']
    db.session.commit()
    return jsonify({'success': True, 'selected_user_id': sel['user_id'], 'selected_student_id': sel['student_id']}), 200


@parents_bp.route('/api/contact-request', methods=['POST'])
@require_parent
def api_parent_contact_request():
    """Асинхронная отправка обращения / запроса созвона от родителя к преподавателю (CallRequest)."""
    data = request.get_json(silent=True) or request.form or {}
    raw_sid = data.get('student_id')
    sid_int = None
    if raw_sid is not None and str(raw_sid).strip():
        try:
            sid_int = int(raw_sid)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Некорректный ученик'}), 400

    ctx = build_parent_children_context(current_user, sid_int)
    sel = ctx['selected']
    if not sel or not sel['student']:
        return jsonify({'success': False, 'error': 'Привязанный ученик не найден'}), 400

    topic = (data.get('topic') or 'Общий вопрос').strip()[:120]
    message = (data.get('message') or '').strip()[:1500]
    if not message:
        return jsonify({'success': False, 'error': 'Пожалуйста, напишите комментарий для преподавателя'}), 400

    preferred_at = None
    raw_dt = (data.get('preferred_at') or '').strip()
    if raw_dt:
        try:
            preferred_at = datetime.fromisoformat(raw_dt.replace('Z', '+00:00')).replace(tzinfo=None)
        except ValueError:
            return jsonify({'success': False, 'error': 'Некорректный формат даты'}), 400

    full_msg = f'[{topic}] {message}'
    req = CallRequest(
        student_id=sel['student'].student_id,
        created_by_user_id=current_user.id,
        preferred_at=preferred_at,
        message=full_msg,
        status='new',
        source='parent_cabinet',
    )
    db.session.add(req)
    db.session.commit()

    mentor_id = getattr(sel['student'], 'mentor_id', None) or getattr(sel['student'], 'teacher_id', None)
    if mentor_id:
        try:
            from app.notifications.service import notify_user
            parent_name = (getattr(current_user, 'full_name', None) or getattr(current_user, 'username', None) or 'Родитель').strip()
            student_name = (sel.get('name') or getattr(sel['student'], 'name', None) or f"Ученик #{sel['student'].student_id}").strip()
            body_lines = [f'Родитель: {parent_name}', f'Ученик: {student_name}']
            if preferred_at:
                body_lines.append(f"Желаемое время: {preferred_at.strftime('%d.%m.%Y %H:%M')}")
            body_lines.append(message)
            notify_user(
                int(mentor_id),
                kind='parent_contact_request',
                title=f'Обращение от родителя ({parent_name}) · {topic}',
                body='\n'.join(body_lines),
                link_url=f'/requests?highlight=call_{req.id}',
                meta={
                    'student_id': sel['student'].student_id,
                    'student_name': student_name,
                    'call_request_id': req.id,
                    'topic': topic,
                    'sender_name': parent_name,
                    'sender_role': 'parent',
                    'sender_role_label': 'Родитель',
                    'message': message,
                    'preferred_at': preferred_at.isoformat() if preferred_at else None,
                    'actor_user_id': current_user.id,
                    'actor_role': 'parent',
                },
            )
            db.session.commit()
        except Exception:
            db.session.rollback()

    return jsonify({'success': True, 'id': req.id, 'message': 'Обращение отправлено преподавателю'}), 201


def _serialize_reschedule(req: LessonRescheduleRequest) -> dict:
    lesson = req.lesson
    student = req.student
    return {
        'id': req.id,
        'lesson_id': req.lesson_id,
        'lesson_topic': (lesson.topic if lesson and lesson.topic else f'Урок #{req.lesson_id}'),
        'lesson_date': lesson.lesson_date.isoformat() if lesson and lesson.lesson_date else None,
        'student_id': req.student_id,
        'student_name': student.name if student else '',
        'requested_by_user_id': req.requested_by_user_id,
        'requested_date': req.requested_date.isoformat() if req.requested_date else None,
        'comment': req.comment or '',
        'status': req.status,
        'teacher_response': req.teacher_response or '',
        'created_at': req.created_at.isoformat() if req.created_at else None,
        'resolved_at': req.resolved_at.isoformat() if req.resolved_at else None,
    }


@parents_bp.route('/api/reschedule-requests', methods=['GET', 'POST'])
@require_parent
def api_parent_reschedule_requests():
    """Список и создание запросов родителя на перенос урока."""
    if request.method == 'GET':
        student_id = request.args.get('student_id', type=int)
        ctx = build_parent_children_context(current_user, student_id)
        allowed_sids = [c['student_id'] for c in ctx['children'] if c['student_id'] and c['can_schedule']]
        if student_id:
            sel = ctx['selected']
            if not sel or not sel['can_schedule'] or not sel['student_id']:
                return jsonify({'success': False, 'error': 'Нет доступа к расписанию этого ученика'}), 403
            allowed_sids = [sel['student_id']]
        if not allowed_sids:
            return jsonify({'success': True, 'requests': []}), 200
        rows = (
            LessonRescheduleRequest.query
            .options(joinedload(LessonRescheduleRequest.lesson), joinedload(LessonRescheduleRequest.student))
            .filter(LessonRescheduleRequest.student_id.in_(allowed_sids))
            .order_by(LessonRescheduleRequest.created_at.desc())
            .limit(50)
            .all()
        )
        return jsonify({'success': True, 'requests': [_serialize_reschedule(r) for r in rows]}), 200

    data = request.get_json(silent=True) or request.form or {}
    try:
        lesson_id = int(data.get('lesson_id'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Укажите предстоящий урок для переноса'}), 400

    lesson = db.session.get(Lesson, lesson_id)
    if not lesson or not lesson.student_id:
        return jsonify({'success': False, 'error': 'Урок не найден'}), 404
    student = db.session.get(Student, lesson.student_id)
    if not student or not student.user_id or not parent_can_access_area(current_user.id, student.user_id, 'schedule'):
        return jsonify({'success': False, 'error': 'Нет доступа к расписанию этого ученика'}), 403

    comment = (data.get('comment') or '').strip()[:1000]
    if not comment:
        return jsonify({'success': False, 'error': 'Укажите причину или желаемое время переноса'}), 400

    requested_date = None
    raw_date = (data.get('requested_date') or '').strip()
    if raw_date:
        try:
            dt = datetime.fromisoformat(raw_date.replace('Z', '+00:00'))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            requested_date = dt
        except ValueError:
            return jsonify({'success': False, 'error': 'Некорректный формат желаемой даты'}), 400

    req = LessonRescheduleRequest(
        lesson_id=lesson.lesson_id,
        student_id=student.student_id,
        requested_by_user_id=current_user.id,
        requested_date=requested_date,
        comment=comment,
        status='pending',
        created_at=utc_now(),
    )
    db.session.add(req)
    db.session.commit()

    teacher_id = lesson.teacher_id or getattr(student, 'mentor_id', None)
    if teacher_id:
        try:
            from app.notifications.service import notify_user
            parent_name = (getattr(current_user, 'full_name', None) or getattr(current_user, 'username', None) or 'Родитель').strip()
            student_name = (student.name or f'Ученик #{student.student_id}').strip()
            lesson_topic = (lesson.topic or f'Урок #{lesson.lesson_id}').strip()
            body_lines = [f'Родитель: {parent_name}', f'Ученик: {student_name}', f'Урок: {lesson_topic}']
            if requested_date:
                body_lines.append(f"Желаемая дата: {requested_date.strftime('%d.%m.%Y %H:%M')}")
            body_lines.append(comment)
            notify_user(
                int(teacher_id),
                kind='lesson_reschedule_requested',
                title=f'Запрос переноса от родителя ({parent_name})',
                body='\n'.join(body_lines),
                link_url=f'/requests?tab=reschedule&highlight=reschedule_{req.id}',
                meta={
                    'lesson_id': lesson.lesson_id,
                    'lesson_topic': lesson_topic,
                    'lesson_date': lesson.lesson_date.isoformat() if lesson.lesson_date else None,
                    'requested_date': requested_date.isoformat() if requested_date else None,
                    'student_id': student.student_id,
                    'student_name': student_name,
                    'reschedule_request_id': req.id,
                    'sender_name': parent_name,
                    'sender_role': 'parent',
                    'sender_role_label': 'Родитель',
                    'comment': comment,
                    'actor_user_id': current_user.id,
                    'actor_role': 'parent',
                },
            )
            db.session.commit()
        except Exception:
            db.session.rollback()

    return jsonify({'success': True, 'request': _serialize_reschedule(req)}), 201


@parents_bp.route('/api/reschedule-requests/<int:req_id>/cancel', methods=['POST'])
@require_parent
def api_parent_cancel_reschedule(req_id: int):
    req = db.session.get(LessonRescheduleRequest, req_id)
    if not req or req.requested_by_user_id != current_user.id:
        return jsonify({'success': False, 'error': 'Запрос не найден'}), 404
    if req.status != 'pending':
        return jsonify({'success': False, 'error': 'Запрос уже обработан'}), 400
    req.status = 'cancelled'
    req.resolved_at = utc_now()
    db.session.commit()
    return jsonify({'success': True, 'request': _serialize_reschedule(req)}), 200


@parents_bp.route('/api/teacher/reschedule-requests', methods=['GET'])
@login_required
def api_teacher_reschedule_requests():
    """Входящие запросы на перенос урока для преподавателя/админа."""
    if current_user.is_student() or current_user.is_parent():
        abort(403)
    status_filter = (request.args.get('status') or 'pending').strip().lower()
    query = LessonRescheduleRequest.query.options(
        joinedload(LessonRescheduleRequest.lesson),
        joinedload(LessonRescheduleRequest.student),
    )
    if status_filter and status_filter != 'all':
        query = query.filter(LessonRescheduleRequest.status == status_filter)
    rows = query.order_by(LessonRescheduleRequest.created_at.desc()).limit(50).all()
    from app.utils.relationship_scope import is_creator_or_admin
    is_admin_viewer = is_creator_or_admin(current_user)
    visible = [
        _serialize_reschedule(r)
        for r in rows
        if r.student
        and can_user_access_student(current_user, student_user_id=r.student.user_id, student_platform_id=r.student.student_id)
        and (is_admin_viewer or (r.lesson and getattr(r.lesson, 'teacher_id', None) == current_user.id))
    ]
    return jsonify({'success': True, 'requests': visible}), 200


@parents_bp.route('/api/teacher/reschedule-requests/<int:req_id>/resolve', methods=['POST'])
@login_required
def api_teacher_resolve_reschedule(req_id: int):
    """Одобрение или отклонение запроса на перенос преподавателем."""
    if current_user.is_student() or current_user.is_parent():
        abort(403)
    req = db.session.get(LessonRescheduleRequest, req_id)
    if not req:
        return jsonify({'success': False, 'error': 'Запрос не найден'}), 404
    student = db.session.get(Student, req.student_id)
    if not student or not can_user_access_student(current_user, student_user_id=student.user_id, student_platform_id=student.student_id):
        abort(403)
    from app.utils.relationship_scope import is_creator_or_admin
    if not is_creator_or_admin(current_user):
        if not req.lesson or getattr(req.lesson, 'teacher_id', None) != current_user.id:
            abort(403)
    if req.status != 'pending':
        return jsonify({'success': False, 'error': 'Запрос уже обработан'}), 400

    data = request.get_json(silent=True) or request.form or {}
    decision = (data.get('decision') or data.get('status') or '').strip().lower()
    if decision not in {'approved', 'declined'}:
        return jsonify({'success': False, 'error': 'Укажите решение: approved или declined'}), 400

    teacher_response = (data.get('teacher_response') or '').strip()[:1000]
    req.status = decision
    req.teacher_response = teacher_response or None
    req.resolved_by_user_id = current_user.id
    req.resolved_at = utc_now()

    if decision == 'approved' and req.lesson and req.requested_date:
        from datetime import timezone as _tz
        old_dt = req.lesson.lesson_date
        new_dt = req.requested_date
        req.lesson.lesson_date = new_dt.replace(tzinfo=None)
        req.lesson.is_rescheduled = True
        try:
            from app.models import LessonRescheduleEvent
            requester_obj = db.session.get(User, req.requested_by_user_id) if req.requested_by_user_id else None
            req_role = 'parent' if (requester_obj and requester_obj.is_parent()) else ('student' if (requester_obj and requester_obj.is_student()) else 'teacher')
            old_aware = old_dt.replace(tzinfo=_tz.utc) if (old_dt and getattr(old_dt, 'tzinfo', None) is None) else old_dt
            new_aware = new_dt.replace(tzinfo=_tz.utc) if (new_dt and getattr(new_dt, 'tzinfo', None) is None) else new_dt
            db.session.add(LessonRescheduleEvent(
                lesson_id=req.lesson.lesson_id,
                student_id=req.lesson.student_id,
                teacher_id=req.lesson.teacher_id,
                old_date=old_aware,
                new_date=new_aware,
                initiated_by_role=req_role,
                initiated_by_user_id=req.requested_by_user_id,
                reason=(req.comment or 'reschedule_request_approved'),
            ))
        except Exception:
            pass

    db.session.commit()

    try:
        from app.notifications.service import notify_user
        label = 'одобрен' if decision == 'approved' else 'отклонён'
        teacher_name = (getattr(current_user, 'full_name', None) or getattr(current_user, 'username', None) or 'Преподаватель').strip()
        lesson_topic = (req.lesson.topic if req.lesson and req.lesson.topic else f'Урок #{req.lesson_id}')
        notify_user(
            req.requested_by_user_id,
            kind='lesson_reschedule_resolved',
            title=f'Запрос переноса урока {label}',
            body=teacher_response or f'Статус запроса: {label}.',
            link_url='/parents/schedule',
            meta={
                'lesson_id': req.lesson_id,
                'lesson_topic': lesson_topic,
                'student_id': req.student_id,
                'student_name': student.name if student else '',
                'reschedule_request_id': req.id,
                'decision': decision,
                'teacher_name': teacher_name,
                'teacher_response': teacher_response or '',
                'recipient_role': 'parent',
            },
        )
        db.session.commit()
    except Exception:
        db.session.rollback()

    return jsonify({'success': True, 'request': _serialize_reschedule(req)}), 200


@parents_bp.route('/api/notification-preferences', methods=['GET', 'POST'])
@require_parent
def api_parent_notification_preferences():
    """Чтение и асинхронное сохранение матрицы уведомлений родителя + тихих часов."""
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        prefs_payload = data.get('preferences')
        valid_kinds = {item[0] for item in PARENT_NOTIFICATION_EVENTS}
        if isinstance(prefs_payload, dict):
            for kind, enabled in prefs_payload.items():
                if kind not in valid_kinds:
                    continue
                is_en = bool(enabled)
                row = UserNotificationPreference.query.filter_by(
                    user_id=current_user.id, role='parent', event_kind=kind
                ).first()
                if row:
                    row.is_enabled = is_en
                else:
                    db.session.add(UserNotificationPreference(
                        user_id=current_user.id, role='parent', event_kind=kind, is_enabled=is_en
                    ))
                if profile is not None:
                    attr = f'tg_notify_{kind}'
                    if hasattr(profile, attr):
                        setattr(profile, attr, is_en)

        if profile is None and ('quiet_hours_start' in data or 'quiet_hours_end' in data):
            profile = UserProfile(user_id=current_user.id)
            db.session.add(profile)
        if profile is not None:
            if 'quiet_hours_start' in data:
                profile.tg_quiet_hours_start = parse_quiet_hour_int(data.get('quiet_hours_start'))
            if 'quiet_hours_end' in data:
                profile.tg_quiet_hours_end = parse_quiet_hour_int(data.get('quiet_hours_end'))
        db.session.commit()

    stored = {
        r.event_kind: bool(r.is_enabled)
        for r in UserNotificationPreference.query.filter_by(user_id=current_user.id, role='parent').all()
    }
    items = []
    for kind, label, desc, group in PARENT_NOTIFICATION_EVENTS:
        default_val = True
        if profile is not None and hasattr(profile, f'tg_notify_{kind}'):
            val = getattr(profile, f'tg_notify_{kind}')
            if val is not None:
                default_val = bool(val)
        items.append({
            'kind': kind,
            'label': label,
            'description': desc,
            'group': group,
            'enabled': stored.get(kind, default_val),
        })

    return jsonify({
        'success': True,
        'preferences': items,
        'quiet_hours_start': format_quiet_hour_str(profile.tg_quiet_hours_start if profile else None),
        'quiet_hours_end': format_quiet_hour_str(profile.tg_quiet_hours_end if profile else None),
    }), 200
