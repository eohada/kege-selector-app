"""Opt-in, role-scoped Telegram summaries using the existing delivery outbox."""
from __future__ import annotations

import hashlib
import html
import json
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import or_

from app.models import Assignment, Lesson, Student, Submission, User, UserProfile, db
from core.db_models import UserNotificationPreference
from app.telegram.application import available_contexts
from app.telegram.family_access import parent_students
from app.utils.datetime_utc import effective_timezone_name
from app.utils.timezone import format_viewer_dt, local_day_bounds_utc, parse_local_to_utc, utc_now

PERIODS = ('morning', 'evening', 'weekly')
ROLES = ('teacher', 'tutor', 'student', 'parent', 'admin', 'creator')
DEFAULTS = {'morning': '08:00', 'evening': '19:00', 'weekly': '10:00'}


def _legacy_morning_enabled(user_id):
    if os.environ.get('TELEGRAM_DAILY_DIGEST_DISABLED', '').strip().lower() in {'1', 'true', 'yes', 'on'}:
        return False
    profile = UserProfile.query.filter_by(user_id=user_id).first()
    if not profile:
        return False
    preference = UserNotificationPreference.query.filter_by(
        user_id=user_id, role='student', event_kind='daily_digest').first()
    return bool(preference.is_enabled if preference else profile.tg_notify_daily_digest)


class TelegramDigestPreference(db.Model):
    __tablename__ = 'telegram_digest_preferences'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False, index=True)
    role = db.Column(db.String(20), nullable=False)
    period = db.Column(db.String(12), nullable=False)
    wall_time = db.Column(db.String(5), nullable=False)
    weekday = db.Column(db.Integer, nullable=False, default=0)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (db.UniqueConstraint('user_id', 'role', 'period', name='uq_telegram_digest_role_period'),)


def preferences(user, role):
    if role not in available_contexts(user):
        return []
    rows = {r.period: r for r in TelegramDigestPreference.query.filter_by(user_id=user.id, role=role).all()}
    legacy = role == 'student' and 'morning' not in rows and _legacy_morning_enabled(user.id)
    return [{'period': p, 'time': rows[p].wall_time if p in rows else DEFAULTS[p],
             'weekday': rows[p].weekday if p in rows else 0,
             'enabled': rows[p].enabled if p in rows else (legacy and p == 'morning')} for p in PERIODS]


def set_preference(user, role, data):
    from app.telegram.workspace import WorkspaceError
    if role not in available_contexts(user):
        raise WorkspaceError('invalid_context')
    period, wall, weekday, enabled = (data.get(k) for k in ('period', 'time', 'weekday', 'enabled'))
    try:
        parsed = datetime.strptime(str(wall), '%H:%M').time()
        if parsed.strftime('%H:%M') != wall or period not in PERIODS or type(enabled) is not bool:
            raise ValueError()
        if isinstance(weekday, bool) or not isinstance(weekday, int) or not 0 <= weekday <= 6:
            raise ValueError()
    except (ValueError, TypeError):
        raise WorkspaceError('invalid_digest', 400)
    row = TelegramDigestPreference.query.filter_by(user_id=user.id, role=role, period=period).with_for_update().first()
    if not row:
        from sqlalchemy.exc import IntegrityError
        try:
            with db.session.begin_nested():
                row = TelegramDigestPreference(user_id=user.id, role=role, period=period,
                                               wall_time=wall, weekday=weekday, enabled=enabled)
                db.session.add(row)
                db.session.flush()
        except IntegrityError:
            row = TelegramDigestPreference.query.filter_by(user_id=user.id, role=role, period=period).with_for_update().one()
    row.wall_time, row.weekday, row.enabled = wall, weekday, enabled
    db.session.commit()
    return {'period': period, 'enabled': enabled}


def _scope(user, role):
    from app.telegram.application import _student_ids_for_context
    if role == 'parent':
        return set(parent_students(user, 'all'))
    if role in {'teacher', 'tutor', 'student'}:
        return set(_student_ids_for_context(user, 'teacher' if role == 'tutor' else role))
    return set()


def _scope_hash(user, role):
    # A queued summary must be discarded if any relationship or role was revoked.
    from app.auth.rbac_utils import has_permission
    from app.telegram import sandbox_scope
    perms = [p for p in ('schedule.view', 'assignment.view', 'assignment.grade', 'gradebook.view',
                         'analytics.view', 'support.view') if has_permission(user, p)]
    scope = ({area: sorted(parent_students(user, area).items()) for area in ('schedule', 'learning', 'finance')}
             if role == 'parent' else sorted(_scope(user, role)))
    raw = json.dumps([role, scope, perms, sandbox_scope.enabled()], separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def _content_hash(digest):
    raw = json.dumps(digest, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(raw.encode()).hexdigest()


def build_digest(user, role, period, day):
    from app.auth.rbac_utils import has_permission
    from app.telegram import sandbox_scope
    from app.telegram.workspace import WorkspaceError, product_metrics, sections_for
    if role not in available_contexts(user) or period not in PERIODS:
        raise WorkspaceError('invalid_context')
    if sandbox_scope.enabled() and not sandbox_scope.visible_record(db.session, User, user.id):
        raise WorkspaceError('invalid_context')
    zone = effective_timezone_name(user)
    start_day = day - timedelta(days=7) if period == 'weekly' else day
    start, _ = local_day_bounds_utc(start_day, zone)
    _, end = local_day_bounds_utc(day if period != 'weekly' else day - timedelta(days=1), zone)
    lines, target, target_ids = [], 'home', {}
    scope = _scope(user, role)
    if role in {'teacher', 'tutor', 'student', 'parent'}:
        if role == 'parent':
            schedule_ids = set(parent_students(user, 'schedule'))
            learning_ids = set(parent_students(user, 'learning'))
        else:
            schedule_ids = learning_ids = scope
        if has_permission(user, 'schedule.view'):
            lesson_scope = sandbox_scope.scoped(Lesson.query, Lesson).filter(Lesson.student_id.in_(schedule_ids))
            if role in {'teacher', 'tutor'}:
                # Legacy lessons without a teacher belong only to an unambiguous owner.
                from app.schedule.ownership_service import get_active_tutor_ids_for_student
                legacy = [s.student_id for s in Student.query.filter(Student.student_id.in_(schedule_ids)).all()
                          if get_active_tutor_ids_for_student(s) == {user.id}]
                lesson_scope = lesson_scope.filter(or_(Lesson.teacher_id == user.id,
                    (Lesson.teacher_id.is_(None)) & Lesson.student_id.in_(legacy)))
            lessons = lesson_scope.filter(Lesson.lesson_date >= start, Lesson.lesson_date < end)
            if period in {'weekly', 'evening'}:
                lines.append(f'Проведено уроков: {lessons.filter(Lesson.status == "completed").count()}')
                lines.append(f'Пропущено уроков: {lessons.filter(Lesson.status == "missed").count()}')
                lines.append(f'Отменено уроков: {lessons.filter(Lesson.status.in_(("cancelled", "canceled_student"))).count()}')
            else:
                lines.append(f'Уроков на день: {lessons.filter(Lesson.status.in_(("planned", "in_progress"))).count()}')
            target = 'schedule'
            upcoming = (lesson_scope.filter(Lesson.lesson_date >= utc_now(),
                        Lesson.status.in_(('planned', 'in_progress')))
                        .order_by(Lesson.lesson_date, Lesson.lesson_id).first())
            if upcoming:
                topic = html.escape((upcoming.topic or 'Урок')[:80])
                lines.append('Ближайший урок: ' + topic + ' · ' + format_viewer_dt(upcoming.lesson_date, zone))
                target_ids = {'item_id': upcoming.lesson_id}
                if role == 'parent':
                    target_ids['child_id'] = upcoming.student_id
            if (role in {'teacher', 'tutor'} and period == 'morning'
                    and day == utc_now().astimezone(ZoneInfo(zone)).date()):
                from app.schedule.telegram_commands import free_slots
                slots = free_slots(user, {'date': day.isoformat(), 'duration': 60}, limit=3, spaced=True)
                if slots:
                    lines.append('Свободные окна сегодня (60 мин): ' + ', '.join(slots))
        if has_permission(user, 'assignment.view'):
            works = sandbox_scope.scoped(db.session.query(Submission).join(Assignment), Assignment).filter(
                Submission.student_id.in_(learning_ids), Assignment.is_active.is_(True))
            if role in {'teacher', 'tutor'}:
                works = works.filter(or_(Assignment.created_by_id == user.id,
                    db.session.query(Lesson.lesson_id).filter(Lesson.lesson_id == Assignment.lesson_id,
                                                             Lesson.teacher_id == user.id).exists()))
                if has_permission(user, 'assignment.grade'):
                    pending = works.filter(Submission.status.in_(('SUBMITTED', 'IN_REVIEW', 'NEEDS_MANUAL_REVIEW')))
                    count = pending.count()
                    lines.append(f'Работ на проверке: {count}')
                    if count:
                        target = 'review'
                        first = pending.order_by(Submission.submitted_at.asc().nullsfirst(), Submission.submission_id).first()
                        if first:
                            target_ids = {'assignment_id': first.assignment_id, 'submission_id': first.submission_id,
                                          'student_id': first.student_id}
                overdue = works.filter(Submission.status.in_(('ASSIGNED', 'IN_PROGRESS', 'RETURNED')),
                                       Assignment.deadline < utc_now())
                overdue_ids = overdue.with_entities(Submission.student_id).distinct().subquery()
                students = Student.query.filter(Student.student_id.in_(db.session.query(overdue_ids.c.student_id)))
                lines.append(f'Учеников с просрочкой: {students.count()}')
                attention = students.order_by(Student.name, Student.student_id).limit(3).all()
                if attention:
                    lines.append('Требуют внимания: ' + ', '.join(html.escape((s.name or 'Ученик')[:60]) for s in attention))
                    if target != 'review' and 'students' in sections_for(user, role):
                        target, target_ids = 'students', {'item_id': attention[0].student_id}
            else:
                pending = works.filter(Submission.status.in_(('ASSIGNED', 'IN_PROGRESS', 'RETURNED')))
                lines.append(f'Активных работ: {pending.count()}')
                overdue = pending.filter(Assignment.deadline < utc_now())
                lines.append(f'Просрочено: {overdue.count()}')
                urgent = pending.filter(Assignment.deadline.isnot(None)).order_by(
                    Assignment.deadline, Submission.submission_id).first()
                if urgent and role == 'student':
                    assignment = db.session.get(Assignment, urgent.assignment_id)
                    if assignment:
                        lines.append('Ближайший срок: ' + html.escape((assignment.title or 'Работа')[:80]) + ' · ' +
                                     format_viewer_dt(assignment.deadline, zone))
                        target, target_ids = 'homework', {'assignment_id': urgent.assignment_id,
                            'submission_id': urgent.submission_id, 'student_id': urgent.student_id}
                elif role == 'parent' and learning_ids:
                    child = (Student.query.filter(Student.student_id.in_(learning_ids),
                             Student.student_id.in_(overdue.with_entities(Submission.student_id).statement))
                             .order_by(Student.name, Student.student_id).first())
                    if child:
                        lines.append('Просрочки у ребёнка: ' + html.escape((child.name or 'Ребёнок')[:60]))
                        target, target_ids = 'homework', {'child_id': child.student_id}
                if target == 'home':
                    target = 'homework'
            if period == 'weekly':
                published = works.filter(Submission.results_published_at >= start, Submission.results_published_at < end)
                lines.append(f'Опубликовано результатов: {published.count()}')
                from sqlalchemy import func
                average = published.with_entities(func.avg(Submission.percentage)).scalar()
                if average is not None:
                    lines.append(f'Средний результат за неделю: {float(average):.1f}%')
            elif period == 'evening':
                published = works.filter(Submission.results_published_at >= start, Submission.results_published_at < end)
                lines.append(f'Опубликовано результатов: {published.count()}')
        if role in {'teacher', 'tutor', 'student'}:
            from app.timespace.flags import personal_domain_enabled
            if personal_domain_enabled():
                from app.timespace.models import PersonalTask
                tasks = PersonalTask.query.filter_by(owner_user_id=user.id, deleted_at=None, archived_at=None, status='active')
                due = tasks.filter(PersonalTask.planned_on <= day).count()
                lines.append(f'Личных задач к сроку: {due}')
                if target == 'home' and due:
                    target = 'tasks'
        if role == 'parent' or role in {'teacher', 'tutor', 'student'}:
            finance_ids = set(parent_students(user, 'finance')) if role == 'parent' else scope
            balances = Student.query.filter(Student.student_id.in_(finance_ids), Student.lessons_balance.isnot(None))
            if balances.count():
                lines.append(f'Баланс ниже нуля: {balances.filter(Student.lessons_balance < 0).count()}')
        if role == 'student':
            xp = db.session.query(Student.xp).filter(Student.student_id.in_(scope)).scalar()
            if xp is not None:
                lines.append(f'Опыт: {xp} XP')
            low = (sandbox_scope.scoped(db.session.query(Assignment, Submission).join(
                       Submission, Submission.assignment_id == Assignment.assignment_id), Assignment)
                   .filter(Submission.student_id.in_(scope), Submission.results_published_at.isnot(None),
                           Submission.percentage < 60).order_by(Submission.results_published_at.desc()).first())
            if low:
                lines.append('Повторить: ' + html.escape((low[0].title or 'Работа')[:80]))
                if target != 'homework' or not target_ids:
                    target = 'homework'
                    target_ids = {'assignment_id': low[0].assignment_id, 'submission_id': low[1].submission_id,
                                  'student_id': low[1].student_id}
            if has_permission(user, 'gradebook.view'):
                from app.telegram.learning_insights import learning_topics
                recommendations = learning_topics(scope, include_covered=False)['recommendations']
                if recommendations:
                    lines.append('Навык для повторения: ' + html.escape((recommendations[0]['title'] or '')[:80]))
                    if not target_ids:
                        target, target_ids = 'progress', {}
    elif role in {'admin', 'creator'}:
        if has_permission(user, 'analytics.view'):
            from app.auth.registration_approval import PENDING_MARKER, count_pending_registrations
            if period == 'weekly':
                cur_start, _ = local_day_bounds_utc(day - timedelta(days=7), zone)
                _, cur_end = local_day_bounds_utc(day - timedelta(days=1), zone)
                prev_start, _ = local_day_bounds_utc(day - timedelta(days=14), zone)
                prev_end = cur_start
            else:
                cur_start, cur_end = local_day_bounds_utc(day, zone)
                now_utc = utc_now()
                if cur_end > now_utc and day == now_utc.astimezone(ZoneInfo(zone)).date():
                    cur_end = now_utc
                prev_start, prev_end = local_day_bounds_utc(day - timedelta(days=1), zone)

            def _real_reg_count(left, right):
                q = sandbox_scope.scoped(User.query, User).filter(
                    User.created_at >= left,
                    User.created_at < right,
                    or_(User.custom_status.is_(None), User.custom_status != PENDING_MARKER),
                    ~User.username.ilike('qa_pool_%'),
                    ~User.username.ilike('rqa_%'),
                    ~User.username.ilike('demo_%'),
                )
                if hasattr(User, 'is_qa_pool'):
                    q = q.filter(or_(User.is_qa_pool.is_(None), User.is_qa_pool.is_(False)))
                if hasattr(User, 'is_demo_user'):
                    q = q.filter(or_(User.is_demo_user.is_(None), User.is_demo_user.is_(False)))
                return q.count()

            regs_cur = _real_reg_count(cur_start, cur_end)
            regs_prev = _real_reg_count(prev_start, prev_end)
            lessons_done = sandbox_scope.scoped(Lesson.query, Lesson).filter(
                Lesson.lesson_date >= cur_start,
                Lesson.lesson_date < cur_end,
                Lesson.status == 'completed',
            ).count()
            sub_start_naive = cur_start.replace(tzinfo=None)
            sub_end_naive = cur_end.replace(tzinfo=None)
            subs_today = sandbox_scope.scoped(
                db.session.query(Submission).join(Assignment), Assignment
            ).filter(
                Submission.submitted_at.isnot(None),
                Submission.submitted_at >= sub_start_naive,
                Submission.submitted_at < sub_end_naive,
            ).count()
            subs_waiting = sandbox_scope.scoped(
                db.session.query(Submission).join(Assignment), Assignment
            ).filter(
                Assignment.is_active.is_(True),
                Submission.results_published_at.is_(None),
                Submission.status.in_(('SUBMITTED', 'IN_REVIEW', 'NEEDS_MANUAL_REVIEW')),
            ).count()
            pending_regs = count_pending_registrations()
            lines.extend((
                f'Регистрации: {regs_cur}',
                f'Проведено уроков: {lessons_done}',
                f'Предыдущий период: {regs_prev} регистраций',
                f'Сдано ДЗ за день: {subs_today} (ждут проверки: {subs_waiting})',
                f'Заявок на регистрацию: {pending_regs}',
            ))
            target = 'metrics'
        if has_permission(user, 'support.view'):
            from app.models import PlatformBugReport
            support = sandbox_scope.scoped(PlatformBugReport.query, PlatformBugReport).filter(
                PlatformBugReport.status.in_(('new', 'in_progress')))
            count = support.count()
            lines.append(f'Открытых обращений: {count}')
            if count:
                first = support.order_by(PlatformBugReport.created_at, PlatformBugReport.id).first()
                target, target_ids = 'problems', {'item_id': first.id}
            elif target == 'home':
                target = 'problems'
        if has_permission(user, 'task.manage'):
            from app.models import Tasks, TaskReview
            # Count ONLY the real active moderation queue (fix / needs_fix),
            # never the untouched 13k+ bank rows with status NULL or 'new'.
            pending = (sandbox_scope.scoped(db.session.query(Tasks).join(
                TaskReview, TaskReview.task_id == Tasks.task_id), Tasks)
                .filter(Tasks.is_active.is_(True),
                        TaskReview.status.in_(('fix', 'needs_fix'))))
            count = pending.count()
            lines.append(f'Задач на модерации: {count}')
            if count and target in {'home', 'metrics'}:
                first = pending.order_by(Tasks.task_id).first()
                target, target_ids = 'moderation', {'item_id': first.task_id}
    label = {'morning': '☀️ <b>Утренний план</b>', 'evening': '🌙 <b>Итоги дня</b>', 'weekly': '📊 <b>Сводка за неделю</b>'}[period]
    return {'text': label + '\n' + '\n'.join(lines or ['На этот период пока нет событий.']),
            'section': target, 'target_ids': target_ids}


def _quiet(profile, instant, timezone_name=None):
    start, end = profile.tg_quiet_hours_start, profile.tg_quiet_hours_end
    if start is None or end is None or start == end:
        return False
    tz_key = timezone_name or getattr(profile, 'timezone', None) or 'Europe/Moscow'
    try:
        zone = ZoneInfo(tz_key)
    except Exception:
        zone = ZoneInfo('Europe/Moscow')
    hour = instant.astimezone(zone).hour
    return start <= hour < end if start < end else hour >= start or hour < end


def due_day(row, profile, user, now):
    zone = effective_timezone_name(user)
    local = now.astimezone(ZoneInfo(zone))
    for day in (local.date(), local.date() - timedelta(days=1)):
        if row.period == 'weekly' and day.weekday() != row.weekday:
            continue
        try:
            scheduled = parse_local_to_utc(day.isoformat(), row.wall_time, zone, ambiguous_policy='earlier')
        except ValueError:
            continue
        if scheduled > now or now - scheduled >= timedelta(days=1, minutes=15):
            continue
        # Move a quiet-time summary to the first allowed minute; never replay old days.
        for _ in range(24 * 60):
            if not _quiet(profile, scheduled, timezone_name=zone):
                break
            scheduled += timedelta(minutes=1)
        if timedelta(0) <= now - scheduled < timedelta(minutes=15):
            return day
    return None


def produce_digests(now=None):
    from app.telegram import sandbox_scope
    from app.telegram.delivery import enqueue_delivery
    from app.telegram.user_notify import is_notification_enabled_for_user
    from app.telegram.v3.ui import get_mini_app_url
    from urllib.parse import urlencode
    now = now or utc_now()
    count = 0
    rows = (TelegramDigestPreference.query.join(User, User.id == TelegramDigestPreference.user_id)
            .filter(TelegramDigestPreference.enabled.is_(True), User.is_active.is_(True)))
    rows = [(row, False) for row in sandbox_scope.scoped(rows, User).all()]
    # Preserve existing opt-ins until the user saves a workspace schedule.
    legacy_ids = db.session.query(UserNotificationPreference.user_id).filter_by(
        role='student', event_kind='daily_digest', is_enabled=True)
    profiles = (db.session.query(UserProfile).join(User, User.id == UserProfile.user_id)
                .join(Student, Student.user_id == User.id)
                .filter(User.is_active.is_(True), Student.is_active.is_(True), UserProfile.telegram_chat_id.isnot(None),
                        UserProfile.telegram_notifications_enabled.is_(True),
                        or_(UserProfile.tg_notify_daily_digest.is_(True), User.id.in_(legacy_ids.statement))).distinct())
    for profile in sandbox_scope.scoped(profiles, User).all():
        if (not _legacy_morning_enabled(profile.user_id)
                or TelegramDigestPreference.query.filter_by(
                    user_id=profile.user_id, role='student', period='morning').first()):
            continue
        rows.append((TelegramDigestPreference(user_id=profile.user_id, role='student', period='morning',
                     wall_time=DEFAULTS['morning'], weekday=0, enabled=True), True))
    for row, legacy in rows:
        user = db.session.get(User, row.user_id)
        profile = UserProfile.query.filter_by(user_id=row.user_id).first()
        if not profile or not profile.telegram_chat_id or not profile.telegram_notifications_enabled or row.role not in available_contexts(user):
            continue
        if not is_notification_enabled_for_user(user.id, role='teacher' if row.role == 'tutor' else row.role, kind='workspace_digest'):
            continue
        day = due_day(row, profile, user, now)
        if not day or (legacy and day.weekday() == 6):
            continue
        key = f'telegram:workspace-digest:{user.id}:{row.role}:{row.period}:{day.isoformat()}'
        if row.role == 'student' and row.period == 'morning':
            from app.models import TelegramDelivery
            # Share the old key during rollout and recognize earlier workspace deliveries.
            if TelegramDelivery.query.filter_by(dedupe_key=key).first():
                continue
            key = f'telegram:daily-digest:{user.id}:{day.isoformat()}'
        from app.models import TelegramDelivery
        if TelegramDelivery.query.filter_by(dedupe_key=key).first():
            continue
        digest = build_digest(user, row.role, row.period, day)
        url = get_mini_app_url()
        markup = {'inline_keyboard': [[{'text': 'Открыть раздел', 'web_app': {
            'url': url + '?' + urlencode({'section': digest['section'], 'context': row.role,
                                          **digest['target_ids']})}}]]} if url.startswith('https://') else None
        enqueue_delivery(user.id, digest['text'], kind='workspace_digest', dedupe_key=key, reply_markup=markup,
                         meta={'recipient_role': row.role, 'digest_period': row.period,
                               'scope_hash': _scope_hash(user, row.role),
                               'digest_day': day.isoformat(), 'legacy_morning': legacy, 'content_hash': _content_hash(digest),
                               'expires_at': (now + timedelta(minutes=20)).isoformat()})
        db.session.commit()
        count += 1
    return count


def digest_allowed(user_id, meta):
    from app.telegram import sandbox_scope
    user = db.session.get(User, user_id)
    role, period = meta.get('recipient_role'), meta.get('digest_period')
    preference = TelegramDigestPreference.query.filter_by(user_id=user_id, role=role, period=period).first()
    schedule_allowed = (not preference and role == 'student' and period == 'morning' and _legacy_morning_enabled(user_id)
                        if meta.get('legacy_morning') else bool(preference and preference.enabled))
    if not (user and user.is_active and role in available_contexts(user) and period in PERIODS
            and (not sandbox_scope.enabled() or sandbox_scope.visible_record(db.session, User, user_id))
            and schedule_allowed
            and meta.get('scope_hash') == _scope_hash(user, role)):
        return False
    try:
        day = date.fromisoformat(meta['digest_day'])
    except (KeyError, TypeError, ValueError):
        return False
    if meta.get('legacy_morning') and day.weekday() == 6:
        return False
    return meta.get('content_hash') == _content_hash(build_digest(user, role, period, day))
