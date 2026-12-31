"""Explicit lesson lifecycle transitions and auditable non-transition signals."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from math import ceil
from typing import Any

from core.db_models import AuditLog, Course, LearningItem, Lesson, MOSCOW_TZ, Student, db, moscow_now


VALID_LESSON_STATUSES = {"planned", "in_progress", "completed", "cancelled"}


class LessonLifecycleError(ValueError):
    """Raised when a requested transition would make billing/history ambiguous."""


def _moscow_naive(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(MOSCOW_TZ).replace(tzinfo=None)
    return value


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware_value = (value.astimezone(MOSCOW_TZ) if value.tzinfo is not None
                   else value.replace(tzinfo=MOSCOW_TZ))
    return aware_value.isoformat(timespec="microseconds")


def record_lesson_event(
    lesson: Lesson,
    *,
    action: str,
    source: str,
    reason: str,
    actor_user_id: int | None = None,
    metadata: dict[str, Any] | None = None,
    event_key: str | None = None,
) -> bool:
    """Write structured lifecycle provenance in the same transaction as the change."""
    if not lesson or not lesson.lesson_id:
        return False
    if event_key:
        candidates = AuditLog.query.filter_by(
            action=action, entity="Lesson", entity_id=int(lesson.lesson_id)
        ).order_by(AuditLog.id.desc()).all()
        for candidate in candidates:
            try:
                saved = json.loads(candidate.meta_data or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(saved, dict) and saved.get("event_key") == event_key:
                return False

    now = moscow_now()
    payload = {
        "source": str(source)[:80],
        "reason": str(reason)[:240],
        "occurred_at": _iso(now),
        "timezone": "Europe/Moscow",
    }
    if event_key:
        payload["event_key"] = event_key[:240]
    if metadata:
        payload.update(metadata)
    db.session.add(AuditLog(
        timestamp=now,
        user_id=int(actor_user_id) if actor_user_id else None,
        action=str(action)[:50],
        entity="Lesson",
        entity_id=int(lesson.lesson_id),
        status="success",
        meta_data=json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str),
    ))
    return True


def sync_learning_item_status(lesson: Lesson) -> int:
    """Keep course progress aligned with explicit lesson state, never with timer expiry."""
    if not lesson or not lesson.lesson_id:
        return 0
    item_status = {
        "planned": "planned",
        "in_progress": "in_progress",
        "completed": "done",
        # A cancelled meeting leaves the curriculum item uncompleted and schedulable.
        "cancelled": "planned",
    }.get(str(lesson.status or "").lower())
    if item_status is None:
        return 0
    items = LearningItem.query.filter_by(lesson_id=lesson.lesson_id, item_type="lesson").all()
    for item in items:
        item.status = item_status
    return len(items)


def _resolve_lesson_direction_for_billing(lesson: Lesson) -> tuple[str, str | None, str]:
    """Return (exam, subject_code_or_none, level) without silent fallback to 'inf'."""
    from app.schedule.subject_service import normalize_direction_tokens

    course_obj = None
    if getattr(lesson, "exam_course_id", None):
        course_obj = db.session.get(Course, int(lesson.exam_course_id))
    norm_exam, norm_subj, norm_lvl, _ = normalize_direction_tokens(
        subject=lesson.subject,
        title=course_obj.title if course_obj else None,
        slug=course_obj.slug if course_obj else None,
    )
    return norm_exam, (norm_subj or None), norm_lvl


NON_BILLABLE_LESSON_TYPES = {"test", "introductory", "trial", "free"}


def lesson_billing_units(duration) -> int:
    """Return the units used by the lesson billing lifecycle."""
    try:
        minutes = int(duration or 60)
    except (TypeError, ValueError):
        minutes = 60
    return max(1, ceil(minutes / 60))


def deduct_lesson_balance(
    lesson: Lesson,
    *,
    source: str,
    actor_user_id: int | None = None,
) -> tuple[int, int, str] | None:
    """Deduct once, only on an explicit completion transition; audit exact amounts."""
    if not lesson or not lesson.lesson_id or not lesson.student:
        return None
    l_type = str(getattr(lesson, "lesson_type", "") or "").strip().lower()
    if l_type in NON_BILLABLE_LESSON_TYPES:
        record_lesson_event(
            lesson,
            action="lesson.balance_skipped_non_billable",
            source=source,
            reason=f"Урок типа «{l_type}» проведён без списания баланса",
            actor_user_id=actor_user_id,
            metadata={"lesson_type": l_type},
        )
        return None

    claimed = Lesson.query.filter(
        Lesson.lesson_id == int(lesson.lesson_id),
        Lesson.balance_deducted.is_not(True),
    ).update({Lesson.balance_deducted: True}, synchronize_session=False)
    if claimed != 1:
        db.session.refresh(lesson, attribute_names=["balance_deducted"])
        return None

    lesson.balance_deducted = True
    bind = db.session.get_bind()
    is_pg = bool(bind and bind.dialect.name == "postgresql")
    student = (
        Student.query.filter_by(student_id=lesson.student_id).with_for_update().first()
        if is_pg
        else lesson.student
    ) or lesson.student

    try:
        duration = int(lesson.duration or 60)
    except (TypeError, ValueError):
        duration = 60
    units = lesson_billing_units(duration)

    before = int(student.lessons_balance or 0)
    after = before
    subscription_before = subscription_after = None
    subscription_id = None
    source_balance = "student_manual"

    active_subscription = None
    if student.user_id:
        from app.models import UserSubscription
        from app.schedule.subject_service import normalize_direction_tokens

        now = datetime.utcnow().replace(tzinfo=None)
        sub_q = UserSubscription.query.filter_by(
            user_id=student.user_id, status="active"
        ).order_by(
            UserSubscription.ends_at.desc().nullslast(),
            UserSubscription.subscription_id.desc(),
        )
        if is_pg:
            sub_q = sub_q.with_for_update()
        active_subscriptions = sub_q.all()

        l_exam, l_subj, l_lvl = _resolve_lesson_direction_for_billing(lesson)
        scored_matches: list[tuple[int, int, Any]] = []
        general_candidates: list[tuple[int, Any]] = []

        for idx, candidate in enumerate(active_subscriptions):
            if candidate.ends_at and candidate.ends_at < now:
                continue
            plan = candidate.plan if candidate.plan_id else None
            if plan is not None and plan.allow_lessons is False:
                continue
            raw_exam = (candidate.exam or (plan.exam if plan else "") or "").strip()
            raw_subj = (candidate.subject or (plan.subject if plan else "") or "").strip()
            raw_lvl = (candidate.level or (plan.level if plan else "") or "").strip()
            if not raw_exam and not raw_subj:
                has_credit = 1 if (candidate.lessons_remaining is None or int(candidate.lessons_remaining) > 0) else 0
                general_candidates.append((has_credit, candidate))
                continue

            c_exam, c_subj, c_lvl, _ = normalize_direction_tokens(
                exam=raw_exam, subject=raw_subj, level=raw_lvl
            )
            if not l_subj or c_subj != l_subj:
                continue
            if l_exam and c_exam and l_exam != c_exam:
                continue

            score = 10
            if l_exam and c_exam == l_exam:
                score += 5
            if l_lvl and c_lvl == l_lvl:
                score += 3
            if candidate.lessons_remaining is None or int(candidate.lessons_remaining) > 0:
                score += 20
            scored_matches.append((score, -idx, candidate))

        if scored_matches:
            scored_matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
            active_subscription = scored_matches[0][2]
        elif general_candidates:
            general_candidates.sort(key=lambda item: item[0], reverse=True)
            active_subscription = general_candidates[0][1]

    if active_subscription is not None:
        subscription_id = int(active_subscription.subscription_id)
        if active_subscription.lessons_remaining is None:
            source_balance = "subscription_unlimited"
        else:
            subscription_before = int(active_subscription.lessons_remaining)
            subscription_after = max(0, subscription_before - units)
            active_subscription.lessons_remaining = subscription_after
            source_balance = "subscription"
    else:
        after = before - units
        student.lessons_balance = after
        source_balance = "student_manual"

    reason = f"Списание после явного подтверждения проведённого урока #{lesson.lesson_id}"
    try:
        from app.billing.balance_ledger import record_balance_transaction
        tx_balance_after = subscription_after if source_balance == "subscription" and subscription_after is not None else after
        if source_balance != "subscription_unlimited" and units > 0:
            record_balance_transaction(
                student.student_id,
                delta=-int(units),
                balance_after=int(tx_balance_after),
                reason=f"Урок #{lesson.lesson_id}: {(lesson.topic or 'Занятие').strip()[:180]}",
                kind='lesson_deduction',
                lesson_id=lesson.lesson_id,
                actor_user_id=actor_user_id,
            )
    except Exception:
        pass
    record_lesson_event(
        lesson,
        action="lesson.balance_deducted",
        source=source,
        reason=reason,
        actor_user_id=actor_user_id,
        metadata={
            "units": units,
            "duration_minutes": duration,
            "subject": lesson.subject,
            "exam_course_id": getattr(lesson, "exam_course_id", None),
            "source_balance": source_balance,
            "subscription_id": subscription_id,
            "student_balance_before": before,
            "student_balance_after": after,
            "subscription_balance_before": subscription_before,
            "subscription_balance_after": subscription_after,
        },
    )
    try:
        from app.realtime.events import emit_balance_updated
        emit_balance_updated(
            student,
            before=subscription_before if subscription_before is not None else before,
            after=subscription_after if subscription_after is not None else after,
            reason="lesson_completed",
            actor_id=actor_user_id,
            lesson_id=lesson.lesson_id,
            source_balance=source_balance,
            defer_to_commit=True,
        )
    except Exception:
        pass
    return before, after, reason


def transition_lesson_status(
    lesson: Lesson,
    target_status: str,
    *,
    source: str,
    reason: str,
    actor_user_id: int | None = None,
    started_at: datetime | None = None,
    conducted_confirmation_reason: str | None = None,
) -> tuple[bool, tuple[int, int, str] | None]:
    """Apply one explicit transition with provenance, curriculum sync, and one-time billing.

    Completion is reserved for the teacher confirmation route; all other callers may
    start/cancel lessons but cannot assert that a session was conducted.
    """
    target = str(target_status or "").strip().lower()
    if target not in VALID_LESSON_STATUSES:
        raise LessonLifecycleError("Недопустимый статус урока.")
    bind = db.session.get_bind()
    is_pg = bool(bind and bind.dialect.name == "postgresql")
    if is_pg and getattr(lesson, "lesson_id", None):
        locked_lesson = (
            Lesson.query.filter_by(lesson_id=int(lesson.lesson_id))
            .populate_existing()
            .with_for_update()
            .first()
        )
        if locked_lesson is not None:
            lesson = locked_lesson
    previous = str(lesson.status or "planned").strip().lower()
    if previous == target:
        return False, None
    confirmation = str(conducted_confirmation_reason or "").strip()
    if target == "completed" and len(confirmation) < 8:
        raise LessonLifecycleError(
            "Завершить урок можно только после отдельного подтверждения преподавателя о проведённом занятии."
        )
    if previous == "completed":
        raise LessonLifecycleError(
            "Проведённый урок нельзя вернуть в запланированные без отдельной корректировки баланса."
        )

    old_started_at = lesson.started_at
    lesson.status = target
    from app.utils.timezone import utc_now as _utc_now
    lesson.updated_at = _utc_now()
    if target == "in_progress":
        lesson.started_at = _moscow_naive(started_at or moscow_now())
    elif target in {"planned", "cancelled"} and previous == "in_progress":
        lesson.started_at = None

    if target == "cancelled":
        resolved_role = "system"
        if actor_user_id:
            try:
                from app.models import User as _User
                actor_u = _User.query.get(int(actor_user_id))
                if actor_u is not None:
                    raw_role = str(getattr(actor_u, "role", "") or "").strip().lower()
                    if raw_role in ("tutor", "teacher") or (hasattr(actor_u, "is_tutor") and actor_u.is_tutor() and not (actor_u.is_admin() or actor_u.is_creator())):
                        resolved_role = "teacher"
                    elif raw_role == "student":
                        resolved_role = "student"
                    elif raw_role == "parent":
                        resolved_role = "parent"
                    elif raw_role in ("admin", "chief_admin", "creator") or (hasattr(actor_u, "is_admin") and (actor_u.is_admin() or actor_u.is_creator())):
                        resolved_role = "admin"
            except Exception:
                pass
        lesson.cancelled_by_role = resolved_role
        lesson.cancelled_by_user_id = int(actor_user_id) if actor_user_id else None
    elif previous == "cancelled" and target in {"planned", "in_progress"}:
        lesson.cancelled_by_role = None
        lesson.cancelled_by_user_id = None

    synced_items = sync_learning_item_status(lesson)
    record_lesson_event(
        lesson,
        action="lesson.status_transition",
        source=source,
        reason=reason,
        actor_user_id=actor_user_id,
        metadata={
            "from_status": previous,
            "to_status": target,
            "started_at_before": _iso(old_started_at),
            "started_at_after": _iso(lesson.started_at),
            "learning_items_synced": synced_items,
            "pedagogical_outcome_recorded": False,
            "conducted_confirmation_reason": confirmation if target == "completed" else None,
        },
    )
    balance_notice = None
    if target == "completed":
        balance_notice = deduct_lesson_balance(
            lesson, source=source, actor_user_id=actor_user_id,
        )
    try:
        from app.realtime.events import emit_lesson_event
        emit_lesson_event(
            "schedule.lesson_status_changed",
            lesson,
            actor_id=actor_user_id,
            extra_payload={"from_status": previous, "to_status": target},
            defer_to_commit=True,
        )
    except Exception:
        pass
    return True, balance_notice


def record_lesson_timer_elapsed(lesson: Lesson, *, now: datetime | None = None) -> bool:
    """Record that allotted time elapsed; this is not proof of a conducted lesson."""
    if not lesson or str(lesson.status or "").lower() != "in_progress" or not lesson.started_at:
        return False
    try:
        duration = max(1, int(lesson.duration or 60))
    except (TypeError, ValueError):
        duration = 60
    started_at = _moscow_naive(lesson.started_at)
    observed_at = _moscow_naive(now or moscow_now())
    threshold = started_at + timedelta(minutes=duration)
    if observed_at < threshold:
        return False
    event_key = f"timer_elapsed:{lesson.lesson_id}:{started_at.isoformat()}:{duration}"
    return record_lesson_event(
        lesson,
        action="lesson.timer_elapsed",
        source="lesson_duration_timer",
        reason="Время по расписанию истекло; факт проведения и педагогический итог не подтверждены.",
        metadata={
            "status_at_signal": str(lesson.status),
            "started_at": started_at.isoformat(timespec="microseconds"),
            "elapsed_threshold_at": _iso(threshold),
            "duration_minutes": duration,
            "balance_deducted": bool(lesson.balance_deducted),
        },
        event_key=event_key,
    )


def record_lesson_outcome_saved(
    lesson: Lesson,
    outcome_id: int | None,
    *,
    actor_user_id: int | None,
    covered_count: int,
    repeat_count: int,
) -> None:
    record_lesson_event(
        lesson,
        action="lesson.pedagogical_outcome_saved",
        source="lesson_room_reflection",
        reason="Преподаватель сохранил структурированный итог занятия.",
        actor_user_id=actor_user_id,
        metadata={
            "outcome_id": outcome_id,
            "covered_count": int(covered_count),
            "repeat_count": int(repeat_count),
        },
    )
