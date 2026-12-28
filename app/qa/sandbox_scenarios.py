"""Sandbox Control Deck: rich baseline seeding, Scenario Factory, Time-Travel,
Reset, and 2nd-session incognito login tokens.

All operations strictly require SANDBOX_MODE (or TESTING) so prod data is never mutated.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import current_app, has_app_context
from werkzeug.security import generate_password_hash

from core.db_models import (
    Assignment,
    Enrollment,
    FamilyTie,
    Lesson,
    ReferralCode,
    Student,
    Submission,
    User,
    UserProfile,
    db,
)
from app.qa.sandbox_mode import (
    _shared_secret,
    clear_sandbox_tg_messages,
    is_sandbox_mode,
    record_sandbox_tg_message,
)

logger = logging.getLogger(__name__)

SANDBOX_BASELINE_ACCOUNTS: tuple[dict[str, Any], ...] = (
    {"username": "sb_admin", "role": "admin", "full_name": "Sandbox Админ", "email": "sb_admin@sandbox.boostudy.local", "is_active": True, "chat_id": 900001090},
    {"username": "sb_teacher", "role": "tutor", "full_name": "Sandbox Преподаватель", "email": "sb_teacher@sandbox.boostudy.local", "is_active": True, "chat_id": 900001080},
    {"username": "sb_student_1", "role": "student", "full_name": "Алексей Смирнов", "email": "sb_student_1@sandbox.boostudy.local", "is_active": True, "chat_id": 900001001, "balance": 5},
    {"username": "sb_student_2", "role": "student", "full_name": "Мария Соколова", "email": "sb_student_2@sandbox.boostudy.local", "is_active": True, "chat_id": 900001002, "balance": 3},
    {"username": "sb_student_3", "role": "student", "full_name": "Дмитрий Волков", "email": "sb_student_3@sandbox.boostudy.local", "is_active": True, "chat_id": 900001003, "balance": 0},
    {"username": "sb_parent", "role": "parent", "full_name": "Елена Смирнова (Родитель)", "email": "sb_parent@sandbox.boostudy.local", "is_active": True, "chat_id": 900001070},
    {"username": "sb_pending", "role": "student", "full_name": "Новый ученик (на модерации)", "email": "sb_pending@sandbox.boostudy.local", "is_active": False, "chat_id": 900001060},
)


def _assert_sandbox_allowed() -> None:
    if is_sandbox_mode():
        return
    if has_app_context() and current_app.config.get("TESTING"):
        return
    raise RuntimeError("Sandbox scenarios are strictly forbidden outside SANDBOX_MODE")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_user_profile(user: User, spec: dict[str, Any]) -> None:
    chat_id = spec.get("chat_id")
    if not chat_id:
        return
    if hasattr(user, "telegram_chat_id"):
        user.telegram_chat_id = chat_id
    if hasattr(user, "tg_id"):
        try:
            user.tg_id = chat_id
        except Exception:
            pass
    try:
        profile = UserProfile.query.filter_by(user_id=user.id).first()
        full_name = str(spec.get("full_name") or user.username)
        parts = full_name.split(None, 1)
        first_name = parts[0][:100]
        last_name = (parts[1] if len(parts) > 1 else "")[:100]
        if profile is None:
            profile = UserProfile(
                user_id=user.id,
                first_name=first_name,
                last_name=last_name,
                telegram_chat_id=chat_id,
                telegram_id=str(chat_id),
            )
            db.session.add(profile)
        else:
            profile.telegram_chat_id = chat_id
            profile.telegram_id = str(chat_id)
            if not profile.first_name:
                profile.first_name = first_name
            if not profile.last_name and last_name:
                profile.last_name = last_name
        for flag in (
            "telegram_notifications_enabled",
            "tg_notify_homework_checked",
            "tg_notify_lesson_reminder",
            "tg_notify_review_queue",
            "tg_notify_homework_assigned",
            "tg_notify_new_file",
        ):
            if hasattr(profile, flag):
                setattr(profile, flag, True)
        db.session.flush()
    except Exception as exc:
        logger.debug("UserProfile ensure skipped for %s: %s", user.username, exc)


def _ensure_enrollment(student_user: User, tutor_user: User | None) -> None:
    if not tutor_user:
        return
    try:
        existing = Enrollment.query.filter_by(student_id=student_user.id, tutor_id=tutor_user.id).first()
        if existing is None:
            db.session.add(
                Enrollment(
                    student_id=student_user.id,
                    tutor_id=tutor_user.id,
                    subject="Информатика (ЕГЭ)",
                    status="active",
                )
            )
        elif existing.status != "active":
            existing.status = "active"
        db.session.flush()
    except Exception as exc:
        logger.debug("Enrollment ensure skipped: %s", exc)


def _ensure_user(spec: dict[str, Any]) -> User:
    user = User.query.filter_by(username=spec["username"]).first()
    if user is None:
        user = User(
            username=spec["username"],
            email=spec["email"],
            password_hash=generate_password_hash("SandboxPass!" + secrets.token_hex(4)),
            role=spec["role"],
            is_active=spec["is_active"],
        )
        if hasattr(user, "full_name"):
            user.full_name = spec["full_name"]
        if hasattr(user, "is_qa_pool"):
            user.is_qa_pool = True
        db.session.add(user)
        db.session.flush()
    else:
        user.role = spec["role"]
        user.is_active = spec["is_active"]
        if hasattr(user, "full_name"):
            user.full_name = spec["full_name"]
        db.session.flush()

    _ensure_user_profile(user, spec)

    if spec["role"] == "student" and spec["username"] != "sb_pending":
        st = Student.query.filter_by(user_id=user.id).first()
        target_bal = int(spec.get("balance", 5))
        if st is None:
            st = Student(
                user_id=user.id,
                name=spec["full_name"],
                email=spec["email"],
                telegram=f"@{spec['username']}",
                telegram_username=spec["username"],
                lessons_balance=target_bal,
                is_active=spec["is_active"],
            )
            db.session.add(st)
            db.session.flush()
        else:
            st.name = spec["full_name"]
            st.lessons_balance = target_bal
            st.telegram = st.telegram or f"@{spec['username']}"
            st.telegram_username = st.telegram_username or spec["username"]
            st.is_active = spec["is_active"]
            db.session.flush()
    return user


def seed_sandbox_baseline() -> dict[str, Any]:
    """Create or restore rich connected sandbox data visible to both creator and sb_teacher."""
    _assert_sandbox_allowed()
    users: dict[str, User] = {}
    for spec in SANDBOX_BASELINE_ACCOUNTS:
        users[spec["username"]] = _ensure_user(spec)

    teacher = users["sb_teacher"]
    creator = User.query.filter_by(username="creator").first()
    primary_tutor = creator or teacher
    s1 = users["sb_student_1"]
    s2 = users["sb_student_2"]
    s3 = users["sb_student_3"]
    parent = users["sb_parent"]

    students_list: list[Student] = []
    for su in (s1, s2, s3):
        st = Student.query.filter_by(user_id=su.id).first()
        if st:
            # Link to creator if present (so creator sees all 3 immediately) and keep enrollment for both!
            if hasattr(st, "mentor_id"):
                st.mentor_id = primary_tutor.id
            if hasattr(st, "tutor_id"):
                st.tutor_id = primary_tutor.id
            students_list.append(st)
        _ensure_enrollment(su, teacher)
        if creator:
            _ensure_enrollment(su, creator)

    tie = FamilyTie.query.filter_by(parent_id=parent.id, student_id=s1.id).first()
    if tie is None:
        tie = FamilyTie(parent_id=parent.id, student_id=s1.id, is_confirmed=True)
        db.session.add(tie)
    else:
        tie.is_confirmed = True

    # Seed 3 current-week lessons if none exist yet
    if students_list and Lesson.query.filter(Lesson.topic.like("[SB]%")).count() == 0:
        now = _utcnow()
        lesson_specs = [
            (students_list[0], now - timedelta(days=1), "completed", "[SB] Разбор задач №1–5 (ЕГЭ)"),
            (students_list[1], now + timedelta(hours=2), "planned", "[SB] Комбинаторика и Python"),
            (students_list[0], now + timedelta(days=1), "planned", "[SB] Рекурсия и графы"),
        ]
        for st, dt, status, topic in lesson_specs:
            lesson = Lesson(
                student_id=st.student_id,
                teacher_id=primary_tutor.id,
                subject="Информатика (ЕГЭ)",
                lesson_type="regular",
                lesson_date=dt,
                duration=60,
                status=status,
                topic=topic,
                notes="# Стартовый план занятия (Sandbox)\nprint('BooStudy Sandbox Ready')\n",
            )
            if hasattr(lesson, "lesson_format"):
                lesson.lesson_format = "online"
            db.session.add(lesson)

    # Seed 2 baseline assignments (1 active, 1 submitted ready for 1-click review)
    if students_list and Assignment.query.filter(Assignment.title.like("[SB]%")).count() == 0:
        now = _utcnow()
        a_active = Assignment(
            title="[SB] ДЗ: Циклы и списки Python",
            description="Активная работа с кодом для быстрого теста ученика.",
            assignment_type="homework",
            deadline=now + timedelta(days=3),
            hide_before_start=False,
            hard_deadline=False,
            created_by_id=primary_tutor.id,
            is_active=True,
        )
        a_review = Assignment(
            title="[SB] ДЗ: На проверке (для теста TG)",
            description="Сданная работа — нажмите «Завершить проверку», чтобы мгновенно увидеть перехваченное TG-уведомление.",
            assignment_type="homework",
            deadline=now + timedelta(days=1),
            hide_before_start=False,
            hard_deadline=False,
            created_by_id=primary_tutor.id,
            is_active=True,
        )
        db.session.add_all([a_active, a_review])
        db.session.flush()
        db.session.add(
            Submission(
                assignment_id=a_active.assignment_id,
                student_id=students_list[0].student_id,
                status="ASSIGNED",
                assigned_at=now,
                is_late=False,
            )
        )
        db.session.add(
            Submission(
                assignment_id=a_review.assignment_id,
                student_id=students_list[0].student_id,
                status="SUBMITTED",
                assigned_at=now - timedelta(hours=4),
                submitted_at=now - timedelta(minutes=20),
                is_late=False,
            )
        )

    db.session.commit()
    return {
        "accounts": list(users.keys()),
        "count": len(users),
        "students_count": len(students_list),
    }


def _get_baseline_pair() -> tuple[User, User, Student]:
    seed_sandbox_baseline()
    teacher = User.query.filter_by(username="sb_teacher").first()
    student_user = User.query.filter_by(username="sb_student_1").first()
    student = Student.query.filter_by(user_id=student_user.id).first()
    return teacher, student_user, student


def create_live_lesson_scenario() -> dict[str, Any]:
    """Create an active live lesson right now between sb_teacher/creator and sb_student_1."""
    _assert_sandbox_allowed()
    teacher, student_user, student = _get_baseline_pair()
    creator = User.query.filter_by(username="creator").first()
    actor_teacher = creator or teacher
    now = _utcnow()
    lesson = Lesson(
        student_id=student.student_id,
        teacher_id=actor_teacher.id,
        subject="Информатика (Sandbox)",
        lesson_type="regular",
        lesson_date=now,
        duration=60,
        status="in_progress",
        topic="[SB] Живой урок: Графы и Python",
        notes="# Стартовый Python-код для теста комнаты\nprint('Hello, BooStudy Sandbox!')\n",
    )
    if hasattr(lesson, "lesson_format"):
        lesson.lesson_format = "online"
    db.session.add(lesson)
    db.session.commit()

    record_sandbox_tg_message(
        chat_id=getattr(student_user, "telegram_chat_id", None) or student_user.id,
        text=(
            "<b>Живой урок начался!</b>\n"
            f"Тема: {lesson.topic}\n"
            f"Преподаватель: {getattr(actor_teacher, 'full_name', None) or actor_teacher.username}"
        ),
        reply_markup={"inline_keyboard": [[{"text": "Открыть урок", "url": f"/lessons/{lesson.lesson_id}"}]]},
        method="sendMessage",
    )

    return {
        "scenario": "live_lesson",
        "lesson_id": lesson.lesson_id,
        "topic": lesson.topic,
        "url": f"/lessons/{lesson.lesson_id}",
        "message": f"Создан живой урок #{lesson.lesson_id}",
    }


def create_homework_edge_cases_scenario() -> dict[str, Any]:
    """Create 4 homework assignments covering all edge cases + 1 pending review submission."""
    _assert_sandbox_allowed()
    teacher, student_user, student = _get_baseline_pair()
    creator = User.query.filter_by(username="creator").first()
    actor_teacher = creator or teacher
    now = _utcnow()

    specs = [
        {"title": "[SB] ДЗ #1: Обычная активная работа", "description": "Стандартная работа с Python-кодом.", "deadline": now + timedelta(days=2), "hide_before_start": False, "hard_deadline": False, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #2: Без дедлайна", "description": "Крайний случай: deadline = NULL.", "deadline": None, "hide_before_start": False, "hard_deadline": False, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #3: Скрыто до «Начать»", "description": "Условие скрыто до нажатия кнопки старта.", "deadline": now + timedelta(days=1), "hide_before_start": True, "hard_deadline": True, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #4: Просроченный дедлайн", "description": "Дедлайн уже в прошлом.", "deadline": now - timedelta(days=1), "hide_before_start": False, "hard_deadline": True, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #5: На проверке с ответами", "description": "Сданная работа для проверки преподавателем.", "deadline": now + timedelta(hours=12), "hide_before_start": False, "hard_deadline": False, "sub_status": "SUBMITTED"},
    ]

    created_ids: list[int] = []
    for sp in specs:
        a = Assignment(
            title=sp["title"],
            description=sp["description"],
            assignment_type="homework",
            deadline=sp["deadline"],
            hard_deadline=sp["hard_deadline"],
            hide_before_start=sp["hide_before_start"],
            created_by_id=actor_teacher.id,
            is_active=True,
        )
        db.session.add(a)
        db.session.flush()
        sub = Submission(
            assignment_id=a.assignment_id,
            student_id=student.student_id,
            status=sp["sub_status"],
            assigned_at=now,
            submitted_at=now if sp["sub_status"] == "SUBMITTED" else None,
            is_late=(sp["deadline"] is not None and sp["deadline"] < now),
        )
        db.session.add(sub)
        created_ids.append(a.assignment_id)

    db.session.commit()
    record_sandbox_tg_message(
        chat_id=getattr(actor_teacher, "telegram_chat_id", None) or actor_teacher.id,
        text="<b>Новое ДЗ на проверку!</b>\nУченик: Алексей Смирнов\nРабота: [SB] ДЗ #5: На проверке с ответами",
        method="sendMessage",
    )
    return {
        "scenario": "homework_pack",
        "assignment_ids": created_ids,
        "count": len(created_ids),
        "url": "/assignments",
        "message": f"Создано {len(created_ids)} работ (4 крайних случая + 1 на проверке)",
    }


def create_pending_and_parent_scenario() -> dict[str, Any]:
    """Create a pending registration user, a referral code, and a parent↔student tie with 0 balance."""
    _assert_sandbox_allowed()
    seed_sandbox_baseline()
    suffix = secrets.token_hex(3)

    pending_user = User(
        username=f"sb_gen_pending_{suffix}",
        email=f"sb_gen_pending_{suffix}@sandbox.boostudy.local",
        password_hash=generate_password_hash("SandboxPass!" + suffix),
        role="student",
        is_active=False,
    )
    if hasattr(pending_user, "full_name"):
        pending_user.full_name = f"Заявка #{suffix.upper()}"
    db.session.add(pending_user)
    db.session.flush()

    student_user = User(
        username=f"sb_gen_zero_{suffix}",
        email=f"sb_gen_zero_{suffix}@sandbox.boostudy.local",
        password_hash=generate_password_hash("SandboxPass!" + suffix),
        role="student",
        is_active=True,
    )
    if hasattr(student_user, "full_name"):
        student_user.full_name = f"Ученик (Баланс 0) #{suffix.upper()}"
    db.session.add(student_user)
    db.session.flush()

    st = Student(
        user_id=student_user.id,
        name=getattr(student_user, "full_name", student_user.username),
        email=student_user.email,
        lessons_balance=0,
        is_active=True,
    )
    db.session.add(st)

    parent_user = User.query.filter_by(username="sb_parent").first()
    tie = FamilyTie(parent_id=parent_user.id, student_id=student_user.id, is_confirmed=True)
    db.session.add(tie)

    admin_user = User.query.filter_by(username="sb_admin").first() or parent_user
    ref = ReferralCode(
        code=f"SB-{suffix.upper()}",
        creator_id=admin_user.id,
        usage_limit=5,
        usage_count=0,
        is_active=True,
        note="Sandbox scenario referral code",
    )
    db.session.add(ref)
    db.session.commit()

    record_sandbox_tg_message(
        chat_id=getattr(admin_user, "telegram_chat_id", None) or admin_user.id,
        text=(
            "<b>Новая заявка на регистрацию!</b>\n"
            f"Пользователь: {pending_user.username}\n"
            f"Реф-код: <code>{ref.code}</code>"
        ),
        method="sendMessage",
    )

    return {
        "scenario": "pending_and_parent",
        "pending_username": pending_user.username,
        "zero_balance_student": student_user.username,
        "referral_code": ref.code,
        "url": "/admin/users",
        "message": f"Созданы заявка {pending_user.username}, реф-код {ref.code} и связка Родитель↔Ученик",
    }


def shift_sandbox_dates(action: str, *, entity_type: str | None = None, entity_id: int | None = None) -> dict[str, Any]:
    """Time-Travel: shift deadlines/lesson_date on one item or recent sandbox items."""
    _assert_sandbox_allowed()
    now = _utcnow()
    delta_map = {
        "-1d": timedelta(days=-1),
        "-1h": timedelta(hours=-1),
        "+1h": timedelta(hours=1),
        "+1d": timedelta(days=1),
    }

    if entity_type == "assignment" and entity_id:
        sb_assignments = [a for a in [db.session.get(Assignment, int(entity_id))] if a]
        sb_lessons = []
    elif entity_type == "lesson" and entity_id:
        sb_assignments = []
        sb_lessons = [l for l in [db.session.get(Lesson, int(entity_id))] if l]
    else:
        sb_assignments = Assignment.query.filter(Assignment.title.like("[SB]%")).order_by(Assignment.assignment_id.desc()).limit(15).all()
        if not sb_assignments:
            sb_assignments = Assignment.query.order_by(Assignment.assignment_id.desc()).limit(10).all()
        sb_lessons = Lesson.query.filter(Lesson.topic.like("[SB]%")).order_by(Lesson.lesson_id.desc()).limit(10).all()
        if not sb_lessons:
            sb_lessons = Lesson.query.order_by(Lesson.lesson_id.desc()).limit(5).all()

    updated_assignments = 0
    updated_lessons = 0
    new_iso = None

    for a in sb_assignments:
        if action == "overdue_now":
            a.deadline = now - timedelta(minutes=10)
            updated_assignments += 1
        elif action in delta_map:
            base_dt = (a.deadline if a.deadline is not None else now)
            base_dt = base_dt if base_dt.tzinfo else base_dt.replace(tzinfo=timezone.utc)
            a.deadline = base_dt + delta_map[action]
            updated_assignments += 1
        new_iso = a.deadline.isoformat() if a.deadline else None

    for l in sb_lessons:
        if action == "overdue_now":
            l.lesson_date = now - timedelta(minutes=10)
            updated_lessons += 1
        elif action in delta_map and l.lesson_date is not None:
            base_dt = l.lesson_date if l.lesson_date.tzinfo else l.lesson_date.replace(tzinfo=timezone.utc)
            l.lesson_date = base_dt + delta_map[action]
            updated_lessons += 1
        new_iso = l.lesson_date.isoformat() if l.lesson_date else None

    db.session.commit()
    return {
        "action": action,
        "updated_assignments": updated_assignments,
        "updated_lessons": updated_lessons,
        "new_date": new_iso,
        "message": f"Сдвиг '{action}': обновлено ДЗ={updated_assignments}, уроков={updated_lessons}",
    }


def reset_sandbox_data() -> dict[str, Any]:
    """Reset sandbox operational data back to clean baseline. Never touches QA TestCase/BugReport."""
    _assert_sandbox_allowed()
    del_subs = Submission.query.filter(
        Submission.assignment_id.in_(
            db.session.query(Assignment.assignment_id).filter(Assignment.title.like("[SB]%"))
        )
    ).delete(synchronize_session=False)
    del_assign = Assignment.query.filter(Assignment.title.like("[SB]%")).delete(synchronize_session=False)
    del_lessons = Lesson.query.filter(Lesson.topic.like("[SB]%")).delete(synchronize_session=False)
    del_refs = ReferralCode.query.filter(ReferralCode.code.like("SB-%")).delete(synchronize_session=False)

    gen_users = User.query.filter(User.username.like("sb_gen_%")).all()
    del_users = 0
    for u in gen_users:
        FamilyTie.query.filter((FamilyTie.parent_id == u.id) | (FamilyTie.student_id == u.id)).delete(synchronize_session=False)
        Student.query.filter_by(user_id=u.id).delete(synchronize_session=False)
        db.session.delete(u)
        del_users += 1

    db.session.commit()
    del_tg = clear_sandbox_tg_messages()
    seed = seed_sandbox_baseline()
    return {
        "deleted": {
            "submissions": del_subs,
            "assignments": del_assign,
            "lessons": del_lessons,
            "referrals": del_refs,
            "generated_users": del_users,
            "tg_messages": del_tg,
        },
        "baseline": seed,
        "message": "Песочница сброшена к чистому эталонному старту (QA-кейсы и баги сохранены).",
    }


def create_second_session_token(user_id: int, ttl_seconds: int = 120) -> str:
    _assert_sandbox_allowed()
    now = int(time.time())
    payload = {
        "uid": int(user_id),
        "purpose": "sb_second_session",
        "exp": now + max(10, int(ttl_seconds)),
        "nonce": secrets.token_hex(8),
    }
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(_shared_secret(), body.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).decode("ascii").rstrip("=")
    return f"{body}.{sig_b64}"


def verify_second_session_token(token: str) -> int | None:
    if not token or "." not in token:
        return None
    try:
        body, sig_b64 = token.split(".", 1)
        expected = hmac.new(_shared_secret(), body.encode("ascii"), hashlib.sha256).digest()
        pad = "=" * ((4 - len(sig_b64) % 4) % 4)
        if not hmac.compare_digest(expected, base64.urlsafe_b64decode(sig_b64 + pad)):
            return None
        bpad = "=" * ((4 - len(body) % 4) % 4)
        payload = json.loads(base64.urlsafe_b64decode(body + bpad).decode("utf-8"))
        if payload.get("purpose") != "sb_second_session":
            return None
        if int(time.time()) > int(payload.get("exp") or 0):
            return None
        return int(payload["uid"])
    except Exception:
        return None
