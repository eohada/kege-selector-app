"""
Owner Control Center for Teachers: `/admin/teachers` and `/admin/api/teachers/*`
Covers MT-023..MT-030:
  - Team roster, employment status, load limits, subjects, invites
  - Atomic student transfer preview & execute
  - Teacher KPI & SLA analytics
  - Teacher rates & payroll generation, status transitions, UTF-8 BOM CSV export
  - Helper for teacher self-service read-only earnings summary
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import secrets
from datetime import date, datetime, time, timedelta, timezone

from flask import Response, abort, jsonify, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.admin import admin_bp
from app.admin.teacher_transfer import execute_student_transfer, preview_student_transfer
from app.models import (
    Assignment,
    AuditLog,
    CallRequest,
    Enrollment,
    InviteLink,
    Lesson,
    Student,
    Submission,
    TeacherPayout,
    TeacherProfile,
    TeacherRate,
    User,
    UserProfile,
    UserRole,
    db,
    moscow_now,
    utc_now,
)
from app.utils.relationship_scope import get_student_pk_ids_for_tutor

logger = logging.getLogger(__name__)

VALID_EMPLOYMENT_STATUSES = ('active', 'onboarding', 'paused', 'archived')
VALID_PAYOUT_STATUSES = ('draft', 'approved', 'paid')


def _is_owner_or_admin() -> bool:
    if not current_user.is_authenticated:
        return False
    return bool(
        current_user.is_creator()
        or current_user.is_admin()
        or (hasattr(current_user, 'is_chief_admin') and current_user.is_chief_admin())
    )


def _require_owner_or_admin_json():
    if not _is_owner_or_admin():
        return jsonify({'success': False, 'error': 'Доступ запрещён'}), 403
    return None


def _norm_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _parse_date(raw: str | None, fallback: date) -> date:
    if not raw:
        return fallback
    try:
        return datetime.strptime(str(raw).strip()[:10], '%Y-%m-%d').date()
    except Exception:
        return fallback


def _resolve_period(period_key: str | None, start_raw: str | None, end_raw: str | None) -> tuple[date, date]:
    today = utc_now().date()
    key = (period_key or '30d').strip().lower()
    if key == '7d':
        return today - timedelta(days=6), today
    if key == 'month':
        return today.replace(day=1), today
    if key == 'custom':
        s = _parse_date(start_raw, today - timedelta(days=29))
        e = _parse_date(end_raw, today)
        if s > e:
            s, e = e, s
        return s, e
    return today - timedelta(days=29), today


def _get_all_teacher_users() -> list[User]:
    role_user_ids = [
        r[0]
        for r in db.session.query(UserRole.user_id)
        .filter(UserRole.role.in_(('tutor', 'teacher')))
        .distinct()
        .all()
    ]
    q = User.query.filter(
        or_(
            User.role.in_(('tutor', 'teacher')),
            User.id.in_(role_user_ids) if role_user_ids else False,
        )
    ).order_by(User.id.asc())
    return q.all()


def _resolve_rate_for_lesson(
    lesson: Lesson,
    rates: list[TeacherRate],
    default_rate_rub: int,
) -> tuple[int, str]:
    """Return (rate_rub, rate_unit) for a completed lesson."""
    lesson_dt = _norm_utc(lesson.lesson_date)
    lesson_d = lesson_dt.date() if lesson_dt else utc_now().date()
    l_subj = (getattr(lesson, 'subject', None) or '').strip().lower()
    l_fmt = (getattr(lesson, 'lesson_format', None) or '').strip().lower()

    best_score = -1
    best_rate: TeacherRate | None = None
    for r in rates:
        if not r.is_active:
            continue
        if r.effective_from and r.effective_from > lesson_d:
            continue
        score = 1
        r_subj = (r.subject or '').strip().lower()
        r_fmt = (r.lesson_format or '').strip().lower()
        if r_subj:
            if not l_subj or (r_subj not in l_subj and l_subj not in r_subj):
                continue
            score += 4
        if r_fmt:
            if not l_fmt or r_fmt != l_fmt:
                continue
            score += 2
        if score > best_score or (
            score == best_score
            and best_rate is not None
            and r.effective_from >= best_rate.effective_from
        ):
            best_score = score
            best_rate = r

    if best_rate is not None:
        return int(best_rate.rate_rub or 0), (best_rate.rate_unit or 'lesson')
    return int(default_rate_rub or 0), 'lesson'


def _compute_teacher_period_earnings(
    teacher_id: int,
    period_start: date,
    period_end: date,
) -> dict:
    """Strictly compute completed lessons and earnings for one teacher within [period_start, period_end]."""
    tp = TeacherProfile.query.filter_by(user_id=teacher_id).first()
    default_rate = int(getattr(tp, 'default_rate_rub', None) or 0)
    rates = (
        TeacherRate.query.filter_by(teacher_id=teacher_id, is_active=True)
        .order_by(TeacherRate.effective_from.desc(), TeacherRate.id.desc())
        .all()
    )

    start_dt = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(period_end, time.max, tzinfo=timezone.utc)

    lessons = Lesson.query.filter(
        Lesson.teacher_id == teacher_id,
        Lesson.status == 'completed',
        Lesson.lesson_date.isnot(None),
    ).all()

    lessons_count = 0
    minutes_total = 0
    base_amount_rub = 0

    for l in lessons:
        ldt = _norm_utc(l.lesson_date)
        if not ldt or ldt < start_dt or ldt > end_dt:
            continue
        dur = max(1, int(l.duration or 60))
        rate_rub, rate_unit = _resolve_rate_for_lesson(l, rates, default_rate)
        if rate_unit == 'hour':
            amt = int(round(rate_rub * (dur / 60.0)))
        else:
            amt = int(rate_rub)
        lessons_count += 1
        minutes_total += dur
        base_amount_rub += amt

    return {
        'lessons_count': lessons_count,
        'minutes_total': minutes_total,
        'base_amount_rub': base_amount_rub,
        'default_rate_rub': default_rate,
    }


def get_teacher_self_payout_summary(teacher_user_id: int) -> dict:
    """Read-only earnings & payouts summary strictly for the given teacher (profile card)."""
    today = utc_now().date()
    month_start = today.replace(day=1)
    current_month = _compute_teacher_period_earnings(int(teacher_user_id), month_start, today)
    payouts = (
        TeacherPayout.query.filter(
            TeacherPayout.teacher_id == int(teacher_user_id),
            TeacherPayout.status.in_(('approved', 'paid')),
        )
        .order_by(TeacherPayout.period_end.desc(), TeacherPayout.id.desc())
        .limit(6)
        .all()
    )
    return {
        'month_label': month_start.strftime('%m.%Y'),
        'month_lessons_count': current_month['lessons_count'],
        'month_minutes_total': current_month['minutes_total'],
        'month_estimated_rub': current_month['base_amount_rub'],
        'default_rate_rub': current_month['default_rate_rub'],
        'payouts': [
            {
                'id': p.id,
                'period_start': p.period_start.isoformat() if p.period_start else '',
                'period_end': p.period_end.isoformat() if p.period_end else '',
                'lessons_count': int(p.lessons_count or 0),
                'minutes_total': int(p.minutes_total or 0),
                'base_amount_rub': int(p.base_amount_rub or 0),
                'adjustment_rub': int(p.adjustment_rub or 0),
                'adjustment_note': p.adjustment_note or '',
                'total_amount_rub': int(p.total_amount_rub or 0),
                'status': p.status,
                'paid_at': p.paid_at.isoformat() if p.paid_at else None,
            }
            for p in payouts
        ],
    }


# ---------------------------------------------------------------------------
# UI Page
# ---------------------------------------------------------------------------

@admin_bp.route('/admin/teachers')
@login_required
def admin_teachers_control():
    if not _is_owner_or_admin():
        abort(403)
    return render_template('admin/teachers_control.html')


# ---------------------------------------------------------------------------
# API: Team Overview, Profile Edit & Invites
# ---------------------------------------------------------------------------

@admin_bp.route('/admin/api/teachers/overview', methods=['GET'])
@login_required
def api_admin_teachers_overview():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    teachers = _get_all_teacher_users()
    teacher_ids = [t.id for t in teachers]

    profiles_by_uid = {
        tp.user_id: tp
        for tp in TeacherProfile.query.filter(TeacherProfile.user_id.in_(teacher_ids)).all()
    } if teacher_ids else {}

    user_profiles_by_uid = {
        up.user_id: up
        for up in UserProfile.query.filter(UserProfile.user_id.in_(teacher_ids)).all()
    } if teacher_ids else {}

    rates_by_uid: dict[int, list[dict]] = {}
    if teacher_ids:
        for r in (
            TeacherRate.query.filter(TeacherRate.teacher_id.in_(teacher_ids))
            .order_by(TeacherRate.is_active.desc(), TeacherRate.effective_from.desc(), TeacherRate.id.desc())
            .all()
        ):
            rates_by_uid.setdefault(r.teacher_id, []).append(
                {
                    'id': r.id,
                    'teacher_id': r.teacher_id,
                    'subject': r.subject or '',
                    'exam_type': r.exam_type or '',
                    'lesson_format': r.lesson_format or '',
                    'rate_rub': int(r.rate_rub or 0),
                    'rate_unit': r.rate_unit or 'lesson',
                    'effective_from': r.effective_from.isoformat() if r.effective_from else '',
                    'is_active': bool(r.is_active),
                    'notes': r.notes or '',
                }
            )

    rows = []
    for t in teachers:
        tp = profiles_by_uid.get(t.id)
        up = user_profiles_by_uid.get(t.id)
        student_pk_ids = get_student_pk_ids_for_tutor(t.id)
        students = (
            Student.query.filter(Student.student_id.in_(student_pk_ids)).order_by(Student.name.asc()).all()
            if student_pk_ids
            else []
        )
        active_enrs = Enrollment.query.filter_by(tutor_id=t.id, status='active').all()
        enr_subjects_by_uid = {e.student_id: e.subject for e in active_enrs}

        subjects = list(tp.get_subjects_list()) if tp else []
        for e in active_enrs:
            if e.subject and e.subject not in subjects:
                subjects.append(e.subject)

        limit = getattr(tp, 'max_students_limit', None) if tp else None
        active_cnt = len(students)
        load_pct = int(round((active_cnt / limit) * 100)) if (limit and limit > 0) else None
        emp_status = (getattr(tp, 'employment_status', None) or ('active' if t.is_active else 'archived')).strip()

        rows.append(
            {
                'id': t.id,
                'username': t.username,
                'full_name': (getattr(t, 'full_name', None) or t.username),
                'email': getattr(t, 'email', None) or '',
                'is_active': bool(t.is_active),
                'employment_status': emp_status,
                'max_students_limit': limit,
                'active_students_count': active_cnt,
                'load_pct': load_pct,
                'default_rate_rub': getattr(tp, 'default_rate_rub', None) if tp else None,
                'payout_details': (getattr(tp, 'payout_details', None) or '') if tp else '',
                'subjects': subjects,
                'telegram_linked': bool(up and getattr(up, 'telegram_chat_id', None)),
                'timezone': (getattr(up, 'timezone', None) or 'Europe/Moscow') if up else 'Europe/Moscow',
                'last_login_at': t.last_login_at.isoformat() if getattr(t, 'last_login_at', None) else None,
                'rates': rates_by_uid.get(t.id, []),
                'students': [
                    {
                        'student_id': s.student_id,
                        'user_id': s.user_id,
                        'name': s.name,
                        'subject': enr_subjects_by_uid.get(s.user_id) or (s.category or 'Общий курс'),
                        'lessons_balance': int(s.lessons_balance or 0),
                    }
                    for s in students
                ],
            }
        )

    invites = (
        InviteLink.query.filter(InviteLink.role.in_(('tutor', 'teacher')))
        .order_by(InviteLink.created_at.desc())
        .limit(20)
        .all()
    )
    now_msk = moscow_now()
    invite_rows = []
    for inv in invites:
        status = 'active'
        if inv.revoked_at:
            status = 'revoked'
        elif inv.used_at:
            status = 'used'
        elif inv.expires_at and inv.expires_at < now_msk:
            status = 'expired'
        invite_rows.append(
            {
                'invite_id': inv.invite_id,
                'email': inv.email or '',
                'note': inv.note or '',
                'subject': inv.subject or '',
                'status': status,
                'created_at': inv.created_at.isoformat() if inv.created_at else None,
                'expires_at': inv.expires_at.isoformat() if inv.expires_at else None,
                'used_at': inv.used_at.isoformat() if inv.used_at else None,
                'revoked_at': inv.revoked_at.isoformat() if inv.revoked_at else None,
            }
        )

    return jsonify(
        {
            'success': True,
            'teachers': rows,
            'invites': invite_rows,
            'summary': {
                'total_teachers': len(rows),
                'active_teachers': sum(1 for r in rows if r['employment_status'] == 'active'),
                'onboarding_teachers': sum(1 for r in rows if r['employment_status'] == 'onboarding'),
                'total_active_students': sum(r['active_students_count'] for r in rows),
                'overloaded_teachers': sum(1 for r in rows if r['load_pct'] is not None and r['load_pct'] >= 90),
            },
        }
    )


@admin_bp.route('/admin/api/teachers/<int:teacher_id>/profile', methods=['POST'])
@login_required
def api_admin_teacher_profile_update(teacher_id: int):
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    teacher = User.query.get_or_404(teacher_id)
    data = request.get_json(silent=True) or {}

    tp = TeacherProfile.query.filter_by(user_id=teacher.id).first()
    if not tp:
        tp = TeacherProfile(user_id=teacher.id)
        db.session.add(tp)

    if 'employment_status' in data:
        st = str(data.get('employment_status') or 'active').strip().lower()
        if st not in VALID_EMPLOYMENT_STATUSES:
            return jsonify({'success': False, 'error': 'Некорректный статус преподавателя'}), 400
        tp.employment_status = st
        if st == 'archived':
            teacher.is_active = False
        elif st in ('active', 'onboarding', 'paused') and data.get('sync_is_active', True):
            teacher.is_active = True

    if 'max_students_limit' in data:
        raw_lim = data.get('max_students_limit')
        if raw_lim in (None, ''):
            tp.max_students_limit = None
        else:
            try:
                lim = int(raw_lim)
                if lim < 0 or lim > 500:
                    return jsonify({'success': False, 'error': 'Лимит учеников должен быть от 0 до 500'}), 400
                tp.max_students_limit = lim
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'Некорректный лимит учеников'}), 400

    if 'default_rate_rub' in data:
        raw_rate = data.get('default_rate_rub')
        if raw_rate in (None, ''):
            tp.default_rate_rub = None
        else:
            try:
                rate = int(raw_rate)
                if rate < 0 or rate > 200000:
                    return jsonify({'success': False, 'error': 'Некорректная ставка'}), 400
                tp.default_rate_rub = rate
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'Некорректная ставка'}), 400

    if 'subjects' in data:
        raw_subjs = data.get('subjects')
        if isinstance(raw_subjs, list):
            clean = [str(x).strip() for x in raw_subjs if str(x).strip()]
        else:
            clean = [s.strip() for s in str(raw_subjs or '').split(',') if s.strip()]
        tp.subjects_json = json.dumps(clean, ensure_ascii=False)

    if 'payout_details' in data:
        tp.payout_details = str(data.get('payout_details') or '').strip()[:1000] or None

    db.session.add(
        AuditLog(
            user_id=current_user.id,
            action='admin_teacher_profile_updated',
            entity='TeacherProfile',
            entity_id=teacher.id,
            status='success',
            meta_data=json.dumps(
                {
                    'teacher_id': teacher.id,
                    'employment_status': tp.employment_status,
                    'max_students_limit': tp.max_students_limit,
                    'default_rate_rub': tp.default_rate_rub,
                },
                ensure_ascii=False,
            ),
        )
    )
    db.session.commit()
    return jsonify({'success': True})


@admin_bp.route('/admin/api/teachers/invites/create', methods=['POST'])
@login_required
def api_admin_teacher_invite_create():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    email = str(data.get('email') or '').strip()[:200]
    note = str(data.get('note') or '').strip()[:300]
    subject = str(data.get('subject') or '').strip()[:120]
    try:
        expires_days = max(1, min(90, int(data.get('expires_days') or 14)))
    except (TypeError, ValueError):
        expires_days = 14

    raw_token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(raw_token.encode('utf-8')).hexdigest()

    inv = InviteLink(
        token_hash=token_hash,
        email=email,
        role='tutor',
        subject=subject or None,
        note=note or None,
        created_by_user_id=current_user.id,
        created_at=moscow_now(),
        expires_at=moscow_now() + timedelta(days=expires_days),
    )
    db.session.add(inv)
    db.session.commit()

    invite_url = url_for('onboarding.invite_accept', token=raw_token, _external=True)
    return jsonify(
        {
            'success': True,
            'invite_id': inv.invite_id,
            'invite_url': invite_url,
            'expires_at': inv.expires_at.isoformat() if inv.expires_at else None,
        }
    )


@admin_bp.route('/admin/api/teachers/invites/<int:invite_id>/revoke', methods=['POST'])
@login_required
def api_admin_teacher_invite_revoke(invite_id: int):
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    inv = InviteLink.query.get_or_404(invite_id)
    if inv.role not in ('tutor', 'teacher'):
        return jsonify({'success': False, 'error': 'Инвайт не относится к преподавателям'}), 400
    inv.revoked_at = moscow_now()
    db.session.commit()
    return jsonify({'success': True})


# ---------------------------------------------------------------------------
# API: Atomic Student Transfer
# ---------------------------------------------------------------------------

@admin_bp.route('/admin/api/teachers/transfer/preview', methods=['POST'])
@login_required
def api_admin_teacher_transfer_preview():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    try:
        res = preview_student_transfer(
            student_ids=data.get('student_ids') or [],
            from_teacher_id=int(data.get('from_teacher_id') or 0),
            to_teacher_id=int(data.get('to_teacher_id') or 0),
            move_future_lessons=bool(data.get('move_future_lessons', True)),
            reassign_pending_assignments=bool(data.get('reassign_pending_assignments', True)),
            subject_filter=(data.get('subject_filter') or '').strip() or None,
        )
        return jsonify({'success': True, 'preview': res})
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


@admin_bp.route('/admin/api/teachers/transfer/execute', methods=['POST'])
@login_required
def api_admin_teacher_transfer_execute():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    try:
        res = execute_student_transfer(
            student_ids=data.get('student_ids') or [],
            from_teacher_id=int(data.get('from_teacher_id') or 0),
            to_teacher_id=int(data.get('to_teacher_id') or 0),
            actor_user_id=current_user.id,
            move_future_lessons=bool(data.get('move_future_lessons', True)),
            reassign_pending_assignments=bool(data.get('reassign_pending_assignments', True)),
            subject_filter=(data.get('subject_filter') or '').strip() or None,
            notify_new_teacher=bool(data.get('notify_new_teacher', True)),
            reason=(data.get('reason') or '').strip() or None,
        )
        return jsonify(res)
    except ValueError as exc:
        return jsonify({'success': False, 'error': str(exc)}), 400


# ---------------------------------------------------------------------------
# API: Teacher KPI & SLA
# ---------------------------------------------------------------------------

@admin_bp.route('/admin/api/teachers/kpi', methods=['GET'])
@login_required
def api_admin_teachers_kpi():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    period_start, period_end = _resolve_period(
        request.args.get('period'),
        request.args.get('start'),
        request.args.get('end'),
    )
    start_dt = datetime.combine(period_start, time.min, tzinfo=timezone.utc)
    end_dt = datetime.combine(period_end, time.max, tzinfo=timezone.utc)
    now_utc = utc_now()
    stale_cutoff = now_utc - timedelta(hours=48)
    overdue_req_cutoff = now_utc - timedelta(hours=24)

    teachers = _get_all_teacher_users()
    rows = []
    alerts = []

    for t in teachers:
        student_pk_ids = get_student_pk_ids_for_tutor(t.id)

        # Lessons within period
        t_lessons = Lesson.query.filter(
            Lesson.teacher_id == t.id,
            Lesson.lesson_date.isnot(None),
        ).all()
        in_period = []
        for l in t_lessons:
            ldt = _norm_utc(l.lesson_date)
            if ldt and start_dt <= ldt <= end_dt:
                in_period.append(l)

        completed = [l for l in in_period if l.status == 'completed']
        completed_lessons = len(completed)
        completed_minutes = sum(int(l.duration or 60) for l in completed)
        completed_hours = round(completed_minutes / 60.0, 1)

        teacher_cancelled = sum(
            1
            for l in in_period
            if l.status == 'cancelled' and (getattr(l, 'cancelled_by_role', None) == 'teacher')
        )
        all_cancelled = sum(1 for l in in_period if l.status == 'cancelled')
        rescheduled = sum(1 for l in in_period if bool(getattr(l, 'is_rescheduled', False)))
        total_lessons_period = len(in_period)
        teacher_cancel_rate_pct = (
            round((teacher_cancelled / total_lessons_period) * 100.0, 1)
            if total_lessons_period > 0
            else 0.0
        )

        # Submissions grading SLA
        t_subs = (
            Submission.query.join(Assignment, Assignment.assignment_id == Submission.assignment_id)
            .filter(Assignment.created_by_id == t.id)
            .all()
        )
        grading_deltas_h = []
        stale_48h = 0
        for sub in t_subs:
            sub_at = _norm_utc(getattr(sub, 'submitted_at', None))
            grd_at = _norm_utc(getattr(sub, 'graded_at', None))
            if sub_at and grd_at and start_dt <= grd_at <= end_dt and grd_at >= sub_at:
                grading_deltas_h.append((grd_at - sub_at).total_seconds() / 3600.0)
            if sub.status in ('SUBMITTED', 'NEEDS_MANUAL_REVIEW') and sub_at and sub_at < stale_cutoff:
                stale_48h += 1

        avg_grading_hours = round(sum(grading_deltas_h) / len(grading_deltas_h), 1) if grading_deltas_h else None

        # Open & overdue parent/student CallRequests
        open_reqs = 0
        overdue_reqs = 0
        if student_pk_ids:
            req_rows = CallRequest.query.filter(
                CallRequest.student_id.in_(student_pk_ids),
                CallRequest.status.in_(('new', 'in_progress', 'seen')),
            ).all()
            open_reqs = len(req_rows)
            for rq in req_rows:
                cdt = _norm_utc(getattr(rq, 'created_at', None))
                if cdt and cdt < overdue_req_cutoff:
                    overdue_reqs += 1

        health = 'ok'
        reasons = []
        if stale_48h > 0:
            health = 'critical' if stale_48h >= 3 else 'warning'
            reasons.append(f'Зависших ДЗ >48ч: {stale_48h}')
        if overdue_reqs > 0:
            health = 'critical' if overdue_reqs >= 2 else ('warning' if health == 'ok' else health)
            reasons.append(f'Просроченных обращений >24ч: {overdue_reqs}')
        if teacher_cancel_rate_pct >= 15.0 and teacher_cancelled >= 2:
            health = 'critical'
            reasons.append(f'Высокий % отмен преподавателем: {teacher_cancel_rate_pct}%')

        name = getattr(t, 'full_name', None) or t.username
        if reasons:
            alerts.append({'teacher_id': t.id, 'teacher_name': name, 'severity': health, 'reasons': reasons})

        rows.append(
            {
                'teacher_id': t.id,
                'teacher_name': name,
                'username': t.username,
                'active_students_count': len(student_pk_ids),
                'completed_lessons': completed_lessons,
                'completed_hours': completed_hours,
                'avg_grading_hours': avg_grading_hours,
                'stale_submissions_48h': stale_48h,
                'open_call_requests': open_reqs,
                'overdue_call_requests_24h': overdue_reqs,
                'teacher_cancelled_lessons': teacher_cancelled,
                'all_cancelled_lessons': all_cancelled,
                'total_lessons_in_period': total_lessons_period,
                'teacher_cancel_rate_pct': teacher_cancel_rate_pct,
                'rescheduled_lessons': rescheduled,
                'health_status': health,
            }
        )

    return jsonify(
        {
            'success': True,
            'period': {
                'start': period_start.isoformat(),
                'end': period_end.isoformat(),
            },
            'rows': rows,
            'alerts': alerts,
            'totals': {
                'completed_lessons': sum(r['completed_lessons'] for r in rows),
                'completed_hours': round(sum(r['completed_hours'] for r in rows), 1),
                'stale_submissions_48h': sum(r['stale_submissions_48h'] for r in rows),
                'overdue_call_requests_24h': sum(r['overdue_call_requests_24h'] for r in rows),
            },
        }
    )


# ---------------------------------------------------------------------------
# API: Rates & Payroll
# ---------------------------------------------------------------------------

@admin_bp.route('/admin/api/teachers/rates', methods=['GET', 'POST'])
@login_required
def api_admin_teacher_rates():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    if request.method == 'GET':
        teacher_id = request.args.get('teacher_id', type=int)
        q = TeacherRate.query
        if teacher_id:
            q = q.filter_by(teacher_id=teacher_id)
        items = q.order_by(TeacherRate.is_active.desc(), TeacherRate.effective_from.desc(), TeacherRate.id.desc()).all()
        return jsonify(
            {
                'success': True,
                'rates': [
                    {
                        'id': r.id,
                        'teacher_id': r.teacher_id,
                        'teacher_name': (getattr(r.teacher, 'full_name', None) or r.teacher.username) if r.teacher else f'#{r.teacher_id}',
                        'subject': r.subject or '',
                        'exam_type': r.exam_type or '',
                        'lesson_format': r.lesson_format or '',
                        'rate_rub': int(r.rate_rub or 0),
                        'rate_unit': r.rate_unit or 'lesson',
                        'effective_from': r.effective_from.isoformat() if r.effective_from else '',
                        'is_active': bool(r.is_active),
                        'notes': r.notes or '',
                    }
                    for r in items
                ],
            }
        )

    data = request.get_json(silent=True) or {}
    teacher_id = data.get('teacher_id')
    if not teacher_id or not User.query.get(int(teacher_id)):
        return jsonify({'success': False, 'error': 'Преподаватель не найден'}), 400
    try:
        rate_rub = int(data.get('rate_rub'))
        if rate_rub < 0 or rate_rub > 200000:
            raise ValueError()
    except Exception:
        return jsonify({'success': False, 'error': 'Укажите корректную ставку в рублях'}), 400

    rate_unit = str(data.get('rate_unit') or 'lesson').strip().lower()
    if rate_unit not in ('lesson', 'hour'):
        rate_unit = 'lesson'

    eff_date = _parse_date(data.get('effective_from'), utc_now().date())
    row = TeacherRate(
        teacher_id=int(teacher_id),
        subject=(str(data.get('subject') or '').strip()[:100] or None),
        exam_type=(str(data.get('exam_type') or '').strip()[:50] or None),
        lesson_format=(str(data.get('lesson_format') or '').strip()[:30] or None),
        rate_rub=rate_rub,
        rate_unit=rate_unit,
        effective_from=eff_date,
        is_active=bool(data.get('is_active', True)),
        notes=(str(data.get('notes') or '').strip()[:500] or None),
    )
    db.session.add(row)
    db.session.commit()
    return jsonify({'success': True, 'rate_id': row.id})


@admin_bp.route('/admin/api/teachers/rates/<int:rate_id>', methods=['DELETE'])
@login_required
def api_admin_teacher_rate_delete(rate_id: int):
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    row = TeacherRate.query.get_or_404(rate_id)
    row.is_active = False
    db.session.commit()
    return jsonify({'success': True})


@admin_bp.route('/admin/api/teachers/payroll', methods=['GET'])
@login_required
def api_admin_teacher_payroll_list():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    teacher_id = request.args.get('teacher_id', type=int)
    status = (request.args.get('status') or '').strip().lower()
    q = TeacherPayout.query
    if teacher_id:
        q = q.filter_by(teacher_id=teacher_id)
    if status in VALID_PAYOUT_STATUSES:
        q = q.filter_by(status=status)

    payouts = q.order_by(TeacherPayout.period_end.desc(), TeacherPayout.id.desc()).limit(100).all()
    return jsonify(
        {
            'success': True,
            'payouts': [
                {
                    'id': p.id,
                    'teacher_id': p.teacher_id,
                    'teacher_name': (getattr(p.teacher, 'full_name', None) or p.teacher.username) if p.teacher else f'#{p.teacher_id}',
                    'period_start': p.period_start.isoformat() if p.period_start else '',
                    'period_end': p.period_end.isoformat() if p.period_end else '',
                    'lessons_count': int(p.lessons_count or 0),
                    'minutes_total': int(p.minutes_total or 0),
                    'base_amount_rub': int(p.base_amount_rub or 0),
                    'adjustment_rub': int(p.adjustment_rub or 0),
                    'adjustment_note': p.adjustment_note or '',
                    'total_amount_rub': int(p.total_amount_rub or 0),
                    'status': p.status,
                    'paid_at': p.paid_at.isoformat() if p.paid_at else None,
                }
                for p in payouts
            ],
        }
    )


@admin_bp.route('/admin/api/teachers/payroll/generate', methods=['POST'])
@login_required
def api_admin_teacher_payroll_generate():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    data = request.get_json(silent=True) or {}
    today = utc_now().date()
    period_start = _parse_date(data.get('period_start'), today.replace(day=1))
    period_end = _parse_date(data.get('period_end'), today)
    if period_start > period_end:
        period_start, period_end = period_end, period_start

    teacher_id_raw = data.get('teacher_id')
    if teacher_id_raw:
        t = User.query.get(int(teacher_id_raw))
        if not t:
            return jsonify({'success': False, 'error': 'Преподаватель не найден'}), 404
        targets = [t]
    else:
        targets = _get_all_teacher_users()

    created_or_updated = []
    for t in targets:
        calc = _compute_teacher_period_earnings(t.id, period_start, period_end)
        # Avoid double counting: update existing draft for same teacher & exact period if present
        existing = TeacherPayout.query.filter_by(
            teacher_id=t.id,
            period_start=period_start,
            period_end=period_end,
        ).first()
        if existing and existing.status != 'draft':
            # Already approved or paid — never overwrite silently
            created_or_updated.append({'id': existing.id, 'teacher_id': t.id, 'skipped_locked': True})
            continue

        adj = int(existing.adjustment_rub or 0) if existing else 0
        if 'adjustment_rub' in data and teacher_id_raw:
            try:
                adj = int(data.get('adjustment_rub') or 0)
            except (TypeError, ValueError):
                adj = 0
        adj_note = existing.adjustment_note if existing else None
        if 'adjustment_note' in data and teacher_id_raw:
            adj_note = str(data.get('adjustment_note') or '').strip()[:500] or None

        total = max(0, calc['base_amount_rub'] + adj)
        if existing:
            existing.lessons_count = calc['lessons_count']
            existing.minutes_total = calc['minutes_total']
            existing.base_amount_rub = calc['base_amount_rub']
            existing.adjustment_rub = adj
            existing.adjustment_note = adj_note
            existing.total_amount_rub = total
            payout_obj = existing
        else:
            payout_obj = TeacherPayout(
                teacher_id=t.id,
                period_start=period_start,
                period_end=period_end,
                lessons_count=calc['lessons_count'],
                minutes_total=calc['minutes_total'],
                base_amount_rub=calc['base_amount_rub'],
                adjustment_rub=adj,
                adjustment_note=adj_note,
                total_amount_rub=total,
                status='draft',
                created_by_user_id=current_user.id,
            )
            db.session.add(payout_obj)
            db.session.flush()

        created_or_updated.append(
            {
                'id': payout_obj.id,
                'teacher_id': t.id,
                'lessons_count': payout_obj.lessons_count,
                'total_amount_rub': payout_obj.total_amount_rub,
                'status': payout_obj.status,
            }
        )

    db.session.commit()
    return jsonify({'success': True, 'generated': created_or_updated})


@admin_bp.route('/admin/api/teachers/payroll/<int:payout_id>', methods=['PATCH', 'POST'])
@login_required
def api_admin_teacher_payroll_update(payout_id: int):
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    p = TeacherPayout.query.get_or_404(payout_id)
    data = request.get_json(silent=True) or {}

    if 'adjustment_rub' in data:
        try:
            p.adjustment_rub = int(data.get('adjustment_rub') or 0)
        except (TypeError, ValueError):
            return jsonify({'success': False, 'error': 'Некорректная корректировка'}), 400
        p.total_amount_rub = max(0, int(p.base_amount_rub or 0) + int(p.adjustment_rub or 0))

    if 'adjustment_note' in data:
        p.adjustment_note = str(data.get('adjustment_note') or '').strip()[:500] or None

    if 'status' in data:
        new_status = str(data.get('status') or '').strip().lower()
        if new_status not in VALID_PAYOUT_STATUSES:
            return jsonify({'success': False, 'error': 'Некорректный статус ведомости'}), 400
        p.status = new_status
        if new_status == 'paid' and not p.paid_at:
            p.paid_at = utc_now()
        elif new_status != 'paid':
            p.paid_at = None

    db.session.commit()
    return jsonify(
        {
            'success': True,
            'payout': {
                'id': p.id,
                'status': p.status,
                'adjustment_rub': int(p.adjustment_rub or 0),
                'adjustment_note': p.adjustment_note or '',
                'total_amount_rub': int(p.total_amount_rub or 0),
                'paid_at': p.paid_at.isoformat() if p.paid_at else None,
            },
        }
    )


@admin_bp.route('/admin/api/teachers/payroll/export.csv', methods=['GET'])
@login_required
def api_admin_teacher_payroll_export_csv():
    denied = _require_owner_or_admin_json()
    if denied:
        return denied

    teacher_id = request.args.get('teacher_id', type=int)
    payout_id = request.args.get('payout_id', type=int)
    q = TeacherPayout.query
    if payout_id:
        q = q.filter_by(id=payout_id)
    elif teacher_id:
        q = q.filter_by(teacher_id=teacher_id)
    payouts = q.order_by(TeacherPayout.period_end.desc(), TeacherPayout.id.desc()).all()

    buf = io.StringIO()
    buf.write('\ufeff')  # UTF-8 BOM for Russian Excel compatibility
    writer = csv.writer(buf, delimiter=';')
    writer.writerow([
        'ID ведомости',
        'Преподаватель',
        'Логин',
        'Начало периода',
        'Конец периода',
        'Проведено уроков',
        'Минут всего',
        'Базовая сумма (₽)',
        'Корректировка (₽)',
        'Комментарий',
        'Итого к выплате (₽)',
        'Статус',
        'Дата выплаты',
    ])
    status_ru = {'draft': 'Черновик', 'approved': 'Утверждено', 'paid': 'Выплачено'}
    for p in payouts:
        t_name = (getattr(p.teacher, 'full_name', None) or p.teacher.username) if p.teacher else f'#{p.teacher_id}'
        t_user = p.teacher.username if p.teacher else ''
        writer.writerow([
            p.id,
            t_name,
            t_user,
            p.period_start.isoformat() if p.period_start else '',
            p.period_end.isoformat() if p.period_end else '',
            int(p.lessons_count or 0),
            int(p.minutes_total or 0),
            int(p.base_amount_rub or 0),
            int(p.adjustment_rub or 0),
            p.adjustment_note or '',
            int(p.total_amount_rub or 0),
            status_ru.get(p.status, p.status),
            p.paid_at.strftime('%Y-%m-%d %H:%M') if p.paid_at else '',
        ])

    csv_bytes = buf.getvalue().encode('utf-8')
    filename = f"boostudy_teacher_payroll_{utc_now().strftime('%Y%m%d')}.csv"
    return Response(
        csv_bytes,
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{filename}"'},
    )
