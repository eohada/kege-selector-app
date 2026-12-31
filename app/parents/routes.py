"""
Маршруты и API кабинета родителя (BooStudy v3.44.0).
- Редирект legacy /parents/parent/dashboard -> /parents/dashboard
- Контекст выбранного ребёнка (с синхронизацией UserProfile.telegram_selected_child_id)
- Разделы /parents/finances и /parents/progress
- API запросов на перенос урока (LessonRescheduleRequest) для родителя и преподавателя
- API матрицы уведомлений родителя (UserNotificationPreference, role='parent')
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from flask import abort, jsonify, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.orm import joinedload

from app.auth.rbac_utils import require_parent
from app.models import (
    Assignment,
    BalanceTransaction,
    FamilyTie,
    GradebookEntry,
    LearningTrajectory,
    Lesson,
    LessonRescheduleRequest,
    Student,
    StudentSkill,
    Submission,
    TariffPlan,
    User,
    UserNotificationPreference,
    UserProfile,
    UserSubscription,
    db,
)
from app.parents import parents_bp
from app.students.stats_service import StatsService
from app.utils.relationship_scope import (
    can_user_access_student,
    get_confirmed_family_ties_for_parent,
    get_family_ties_for_parent,
    get_parent_tie_access_level,
    parent_can_access_area,
)
from core.db_models import utc_now

logger = logging.getLogger(__name__)

PARENT_NOTIFICATION_EVENTS: tuple[tuple[str, str, str], ...] = (
    ('lesson_reminder', 'Напоминания о начале уроков', 'Уведомление перед стартом занятия ребёнка'),
    ('lesson_scheduled', 'Изменения в расписании', 'Назначение, перенос или отмена урока'),
    ('homework_checked', 'Проверка домашних заданий', 'Когда преподаватель выставит оценку или вернёт работу'),
    ('homework_returned', 'Возврат ДЗ на доработку', 'Если преподаватель попросил доработать задание'),
    ('family_learning_comment', 'Комментарии преподавателя', 'Публичные заметки и обратная связь для семьи'),
    ('low_lessons', 'Низкий баланс занятий', 'Предупреждение, когда остаётся 2 и меньше уроков'),
    ('subscription_expiring', 'Окончание подписки / пакета', 'Напоминание о скором завершении срока пакета'),
    ('daily_digest', 'Ежедневная сводка', 'Краткий дайджест уроков и дедлайнов за день'),
)


def _resolve_student_for_user(student_user: User | None) -> Student | None:
    if not student_user:
        return None
    return Student.query.filter_by(user_id=student_user.id).first()


def _child_display_name(student_user: User | None, student: Student | None = None) -> str:
    if student and (student.name or '').strip():
        return student.name.strip()
    if student_user:
        if getattr(student_user, 'profile', None):
            fn = (student_user.profile.first_name or '').strip()
            ln = (student_user.profile.last_name or '').strip()
            if fn or ln:
                return f'{fn} {ln}'.strip()
        return (getattr(student_user, 'full_name', None) or student_user.username or f'Ученик #{student_user.id}').strip()
    return 'Ученик'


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
            'lessons_balance': int(st.lessons_balance or 0) if st else 0,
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


@parents_bp.route('/finances', methods=['GET'])
@login_required
def parents_finances():
    """Финансы и история баланса занятий выбранного ребёнка."""
    from app.auth.rbac_utils import get_active_role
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
    active_sub = None
    mentor = None
    total_balance = sum(c['lessons_balance'] for c in ctx['children'] if c['can_finance'])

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
            active_sub = next((s for s in subscriptions if (s.status or '').lower() == 'active'), None)
        except Exception as exc:
            logger.warning('Could not load UserSubscription list: %s', exc)
            db.session.rollback()

        mentor_id = getattr(st, 'mentor_id', None) or getattr(st, 'teacher_id', None)
        if mentor_id:
            mentor = db.session.get(User, mentor_id)

    return render_template(
        'sandbox/parents_finances.html',
        parent_children=ctx['children'],
        selected_child=selected,
        total_balance=total_balance,
        transactions=transactions,
        subscriptions=subscriptions,
        active_sub=active_sub,
        mentor=mentor,
    )


@parents_bp.route('/progress', methods=['GET'])
@login_required
def parents_progress():
    """Прогресс, оценки и аналитика выбранного ребёнка."""
    from app.auth.rbac_utils import get_active_role
    active_role = get_active_role()
    if active_role not in ['parent', 'admin', 'creator', 'chief_admin']:
        abort(403)

    requested_sid = request.args.get('student_id', type=int)
    ctx = build_parent_children_context(current_user, requested_sid)
    selected = ctx['selected']

    if selected and current_user.is_parent() and not selected['can_learning']:
        abort(403)

    metrics = {}
    problem_topics = []
    gradebook_entries = []
    trajectories = []
    target_score = None
    forecast_score = None

    if selected and selected['student']:
        st = selected['student']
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
                .limit(25)
                .all()
            )
        except Exception as exc:
            logger.warning('GradebookEntry load failed in parents_progress: %s', exc)
            db.session.rollback()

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
        except Exception as exc:
            logger.warning('LearningTrajectory load failed in parents_progress: %s', exc)
            db.session.rollback()

    return render_template(
        'sandbox/parents_progress.html',
        parent_children=ctx['children'],
        selected_child=selected,
        metrics=metrics,
        problem_topics=problem_topics,
        gradebook_entries=gradebook_entries,
        trajectories=trajectories,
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
            children_data.append({
                'user_id': student_user.id,
                'username': student_user.username,
                'student_id': student.student_id if student else None,
                'student_name': _child_display_name(student_user, student),
                'access_level': (tie.access_level or 'full').strip().lower(),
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

    # POST: create request
    data = request.get_json(silent=True) or request.form or {}
    try:
        lesson_id = int(data.get('lesson_id'))
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Укажите урок для переноса'}), 400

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
            notify_user(
                int(teacher_id),
                kind='lesson_reschedule_requested',
                title=f'Запрос переноса урока ({student.name})',
                body=comment,
                link_url='/schedule',
                meta={'lesson_id': lesson.lesson_id, 'student_id': student.student_id, 'reschedule_request_id': req.id},
            )
        except Exception:
            pass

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
    visible = [
        _serialize_reschedule(r)
        for r in rows
        if r.student and can_user_access_student(current_user, student_user_id=r.student.user_id, student_platform_id=r.student.student_id)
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
        # Store naive UTC/Moscow consistent with existing Lesson.lesson_date
        req.lesson.lesson_date = req.requested_date.replace(tzinfo=None)

    db.session.commit()

    try:
        from app.notifications.service import notify_user
        label = 'одобрен' if decision == 'approved' else 'отклонён'
        notify_user(
            req.requested_by_user_id,
            kind='lesson_reschedule_resolved',
            title=f'Запрос переноса урока {label}',
            body=teacher_response or f'Статус запроса: {label}.',
            link_url='/parents/dashboard',
            meta={'lesson_id': req.lesson_id, 'student_id': req.student_id, 'reschedule_request_id': req.id, 'decision': decision},
        )
    except Exception:
        pass

    return jsonify({'success': True, 'request': _serialize_reschedule(req)}), 200


@parents_bp.route('/api/notification-preferences', methods=['GET', 'POST'])
@require_parent
def api_parent_notification_preferences():
    """Чтение и асинхронное сохранение матрицы уведомлений родителя + тихих часов."""
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        prefs_payload = data.get('preferences')
        valid_kinds = {k for k, _, _ in PARENT_NOTIFICATION_EVENTS}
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
                val = (data.get('quiet_hours_start') or '').strip()
                profile.tg_quiet_hours_start = val[:5] if val else None
            if 'quiet_hours_end' in data:
                val = (data.get('quiet_hours_end') or '').strip()
                profile.tg_quiet_hours_end = val[:5] if val else None
        db.session.commit()

    stored = {
        r.event_kind: bool(r.is_enabled)
        for r in UserNotificationPreference.query.filter_by(user_id=current_user.id, role='parent').all()
    }
    items = []
    for kind, label, desc in PARENT_NOTIFICATION_EVENTS:
        default_val = True
        if profile is not None and hasattr(profile, f'tg_notify_{kind}'):
            val = getattr(profile, f'tg_notify_{kind}')
            if val is not None:
                default_val = bool(val)
        items.append({
            'kind': kind,
            'label': label,
            'description': desc,
            'enabled': stored.get(kind, default_val),
        })

    return jsonify({
        'success': True,
        'preferences': items,
        'quiet_hours_start': (profile.tg_quiet_hours_start if profile else '') or '',
        'quiet_hours_end': (profile.tg_quiet_hours_end if profile else '') or '',
    }), 200
