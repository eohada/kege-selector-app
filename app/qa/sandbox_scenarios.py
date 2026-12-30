"""Sandbox Control Deck: full 3x-role baseline pool with rich relationships,
real tasks & answers for BooStudy OS v3 homework review, Scenario Factory,
flexible Time-Travel, Reset, and 2nd-session incognito login tokens.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import current_app, has_app_context
from werkzeug.security import generate_password_hash

from core.db_models import (
    Answer,
    Assignment,
    AssignmentTask,
    Enrollment,
    FamilyTie,
    Lesson,
    ReferralCode,
    Student,
    Submission,
    Tasks,
    User,
    UserProfile,
    db,
)
from app.qa.sandbox_mode import (
    _shared_secret,
    clear_sandbox_tg_messages,
    is_sandbox_mode,
    record_sandbox_tg_message,
    sandbox_bypass_exposure,
)

logger = logging.getLogger(__name__)

# Single canonical password for ALL sandbox pool accounts (strictly SANDBOX_MODE only).
SANDBOX_DEFAULT_PASSWORD = (os.environ.get("SANDBOX_DEFAULT_PASSWORD") or "SandboxQA!2026").strip()

# Full 3 x 5 = 15 sandbox pool accounts with explicit relationships.
SANDBOX_BASELINE_ACCOUNTS: tuple[dict[str, Any], ...] = (
    # Admins (3)
    {"username": "sb_admin_1", "role": "admin", "full_name": "Админ #1 (Главный)", "email": "sb_admin_1@sandbox.boostudy.local", "is_active": True, "chat_id": 900001091},
    {"username": "sb_admin_2", "role": "admin", "full_name": "Админ #2 (Модератор)", "email": "sb_admin_2@sandbox.boostudy.local", "is_active": True, "chat_id": 900001092},
    {"username": "sb_admin_3", "role": "admin", "full_name": "Админ #3 (Поддержка)", "email": "sb_admin_3@sandbox.boostudy.local", "is_active": True, "chat_id": 900001093},
    # Teachers (3)
    {"username": "sb_teacher_1", "role": "tutor", "full_name": "Анна Морозова · Информатика", "email": "sb_teacher_1@sandbox.boostudy.local", "is_active": True, "chat_id": 900001081},
    {"username": "sb_teacher_2", "role": "tutor", "full_name": "Павел Орлов · Математика", "email": "sb_teacher_2@sandbox.boostudy.local", "is_active": True, "chat_id": 900001082},
    {"username": "sb_teacher_3", "role": "tutor", "full_name": "Ирина Белова · Без учеников", "email": "sb_teacher_3@sandbox.boostudy.local", "is_active": True, "chat_id": 900001083},
    # Students (3)
    {"username": "sb_student_1", "role": "student", "full_name": "Алексей Смирнов", "email": "sb_student_1@sandbox.boostudy.local", "is_active": True, "chat_id": 900001001, "balance": 5},
    {"username": "sb_student_2", "role": "student", "full_name": "Мария Соколова", "email": "sb_student_2@sandbox.boostudy.local", "is_active": True, "chat_id": 900001002, "balance": 3},
    {"username": "sb_student_3", "role": "student", "full_name": "Дмитрий Волков", "email": "sb_student_3@sandbox.boostudy.local", "is_active": True, "chat_id": 900001003, "balance": 0},
    # Parents (3)
    {"username": "sb_parent_1", "role": "parent", "full_name": "Елена Смирнова", "email": "sb_parent_1@sandbox.boostudy.local", "is_active": True, "chat_id": 900001071},
    {"username": "sb_parent_2", "role": "parent", "full_name": "Игорь Соколов", "email": "sb_parent_2@sandbox.boostudy.local", "is_active": True, "chat_id": 900001072},
    {"username": "sb_parent_3", "role": "parent", "full_name": "Ольга Волкова", "email": "sb_parent_3@sandbox.boostudy.local", "is_active": True, "chat_id": 900001073},
    # Pending moderation (3)
    {"username": "sb_pending_1", "role": "student", "full_name": "Заявка #1 (Иван)", "email": "sb_pending_1@sandbox.boostudy.local", "is_active": False, "chat_id": 900001061},
    {"username": "sb_pending_2", "role": "student", "full_name": "Заявка #2 (Алина)", "email": "sb_pending_2@sandbox.boostudy.local", "is_active": False, "chat_id": 900001062},
    {"username": "sb_pending_3", "role": "student", "full_name": "Заявка #3 (Кирилл)", "email": "sb_pending_3@sandbox.boostudy.local", "is_active": False, "chat_id": 900001063},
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
        full_name = str(spec.get("full_name") or user.username).split("·")[0].strip()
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
            profile.first_name = first_name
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


def _ensure_enrollment(student_user: User, tutor_user: User | None, subject: str = "Информатика (ЕГЭ)") -> None:
    if not tutor_user:
        return
    try:
        existing = Enrollment.query.filter_by(student_id=student_user.id, tutor_id=tutor_user.id).first()
        if existing is None:
            db.session.add(
                Enrollment(
                    student_id=student_user.id,
                    tutor_id=tutor_user.id,
                    subject=subject,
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
            password_hash=generate_password_hash(SANDBOX_DEFAULT_PASSWORD),
            role=spec["role"],
            is_active=spec["is_active"],
        )
        if hasattr(user, "full_name"):
            user.full_name = spec["full_name"]
        if hasattr(user, "is_qa_pool"):
            user.is_qa_pool = True
        if not spec["is_active"] and hasattr(user, "custom_status"):
            user.custom_status = "__pending_approval__"
        db.session.add(user)
        db.session.flush()
    else:
        user.role = spec["role"]
        user.is_active = spec["is_active"]
        if is_sandbox_mode() and spec["username"].startswith("sb_"):
            user.password_hash = generate_password_hash(SANDBOX_DEFAULT_PASSWORD)
        if hasattr(user, "full_name"):
            user.full_name = spec["full_name"]
        db.session.flush()

    _ensure_user_profile(user, spec)

    if spec["role"] == "student" and not spec["username"].startswith("sb_pending"):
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
                is_active=True,
            )
            db.session.add(st)
            db.session.flush()
        else:
            st.name = spec["full_name"]
            st.lessons_balance = target_bal
            st.telegram = f"@{spec['username']}"
            st.telegram_username = spec["username"]
            st.is_active = True
            db.session.flush()
    return user


def _ensure_sample_tasks(creator_id: int | None = None, *, count: int = 3, fresh: bool = False) -> list[Tasks]:
    """Ensure real Tasks exist so seeded homework opens directly in BooStudy OS v3."""
    if not fresh:
        existing = Tasks.query.order_by(Tasks.task_id.asc()).limit(count).all()
        if len(existing) >= count:
            return existing
    else:
        existing = []

    base_specs = [
        (1, "<p><strong>Задача 1 (Графы).</strong> На рисунке схема дорог задана таблицей. Определите сумму длин дорог из пункта A в пункт D через пункт C.</p>", "14"),
        (2, "<p><strong>Задача 2 (Логика Python).</strong> Напишите выражение на Python, которое выводит все значения переменных <code>x, y, z</code>, при которых функция <code>(x or y) and not z</code> истинна.</p>", "0 1 0"),
        (5, "<p><strong>Задача 5 (Анализ алгоритмов).</strong> Автомат строит двоичную запись числа N, дописывает сумму цифр по модулю 2 и переводит результат в десятичную систему. Найдите минимальное N, при котором результат больше 43.</p>", "22"),
    ]
    created: list[Tasks] = list(existing)
    while len(created) < count:
        idx = len(created)
        num, html, ans = base_specs[idx % len(base_specs)]
        t = Tasks(
            task_number=num,
            content_html=html,
            answer=ans,
            site_task_id=f"sb-task-{num}-{secrets.token_hex(4)}",
            source_name="Sandbox Bank",
            created_by_id=creator_id,
        )
        db.session.add(t)
        db.session.flush()
        created.append(t)
    return created


def _attach_tasks_to_assignment(assignment: Assignment, submission: Submission, tasks: list[Tasks], *, with_answers: bool) -> list[AssignmentTask]:
    """Attach real Tasks + AssignmentTask + optional student Answer rows (with Python code)."""
    existing_at = AssignmentTask.query.filter_by(assignment_id=assignment.assignment_id).all()
    if existing_at:
        return existing_at
    sample_codes = [
        "edges = {'A': {'B': 4, 'C': 6}, 'C': {'D': 8}}\nprint(edges['A']['C'] + edges['C']['D'])\n",
        "for x in (0, 1):\n    for y in (0, 1):\n        for z in (0, 1):\n            if (x or y) and not z:\n                print(x, y, z)\n",
        "for n in range(1, 100):\n    b = bin(n)[2:]\n    r = int(b + str(b.count('1') % 2), 2)\n    if r > 43:\n        print(n, r)\n        break\n",
    ]
    at_list: list[AssignmentTask] = []
    for idx, t in enumerate(tasks[:3]):
        at = AssignmentTask(
            assignment_id=assignment.assignment_id,
            task_id=t.task_id,
            order_index=idx,
            max_score=1,
            requires_manual_grading=(idx == 1),
        )
        db.session.add(at)
        db.session.flush()
        at_list.append(at)
        if with_answers:
            ans = Answer(
                submission_id=submission.submission_id,
                assignment_task_id=at.assignment_task_id,
                value=str(t.answer or ""),
                is_correct=(idx != 1),
                score=1 if idx != 1 else None,
                max_score=1,
                student_code=sample_codes[idx % len(sample_codes)],
            )
            db.session.add(ans)
    db.session.flush()
    return at_list


def _cleanup_legacy_single_accounts() -> None:
    """Remove old v3.32.0/v3.32.1 non-numbered sb_admin/sb_teacher/sb_parent/sb_pending accounts if present."""
    for old_name in ("sb_admin", "sb_teacher", "sb_parent", "sb_pending"):
        u = User.query.filter_by(username=old_name).first()
        if not u:
            continue
        try:
            Enrollment.query.filter((Enrollment.tutor_id == u.id) | (Enrollment.student_id == u.id)).delete(synchronize_session=False)
            FamilyTie.query.filter((FamilyTie.parent_id == u.id) | (FamilyTie.student_id == u.id)).delete(synchronize_session=False)
            Student.query.filter_by(user_id=u.id).delete(synchronize_session=False)
            UserProfile.query.filter_by(user_id=u.id).delete(synchronize_session=False)
            db.session.delete(u)
            db.session.flush()
        except Exception:
            db.session.rollback()


def seed_sandbox_baseline() -> dict[str, Any]:
    """Create or restore the 3x5=15 sandbox pool with rich ties, lessons, and real homework tasks."""
    _assert_sandbox_allowed()
    with sandbox_bypass_exposure():
        _cleanup_legacy_single_accounts()

        users: dict[str, User] = {}
        for spec in SANDBOX_BASELINE_ACCOUNTS:
            users[spec["username"]] = _ensure_user(spec)

    creator = User.query.filter_by(username="creator").first()
    t1 = users["sb_teacher_1"]  # Анна Морозова -> s1, s2
    t2 = users["sb_teacher_2"]  # Павел Орлов -> s3
    # t3 (Ирина Белова) intentionally has ZERO students!
    s1, s2, s3 = users["sb_student_1"], users["sb_student_2"], users["sb_student_3"]
    p1, p2, p3 = users["sb_parent_1"], users["sb_parent_2"], users["sb_parent_3"]
    primary_tutor = creator or t1

    students_list: list[Student] = []
    for su, tutor, subj in (
        (s1, t1, "Информатика (ЕГЭ)"),
        (s2, t1, "Информатика (ЕГЭ)"),
        (s3, t2, "Математика (ЕГЭ)"),
    ):
        st = Student.query.filter_by(user_id=su.id).first()
        if st:
            if hasattr(st, "mentor_id"):
                st.mentor_id = primary_tutor.id
            if hasattr(st, "tutor_id"):
                st.tutor_id = tutor.id
            students_list.append(st)
        _ensure_enrollment(su, tutor, subject=subj)
        if creator:
            _ensure_enrollment(su, creator, subject=subj)

    for parent, student_user in ((p1, s1), (p2, s2), (p3, s3)):
        tie = FamilyTie.query.filter_by(parent_id=parent.id, student_id=student_user.id).first()
        if tie is None:
            db.session.add(FamilyTie(parent_id=parent.id, student_id=student_user.id, is_confirmed=True))
        else:
            tie.is_confirmed = True

    tasks = _ensure_sample_tasks(creator_id=primary_tutor.id)

    # Seed 3 current-week lessons
    if students_list and Lesson.query.filter(Lesson.topic.like("[SB]%")).count() == 0:
        now = _utcnow()
        for st, dt, status, topic in (
            (students_list[0], now - timedelta(days=1), "completed", "[SB] Разбор задач №1–5 (ЕГЭ)"),
            (students_list[1], now + timedelta(hours=2), "planned", "[SB] Комбинаторика и Python"),
            (students_list[0], now + timedelta(days=1), "planned", "[SB] Рекурсия и графы"),
        ):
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

    # Seed 2 assignments with REAL tasks (3 tasks each) and student answers on the review submission!
    if students_list:
        now = _utcnow()
        with sandbox_bypass_exposure():
            existing_review = Assignment.query.filter_by(title="[SB] ДЗ: На проверке (для теста TG)").first()
            existing_active = Assignment.query.filter_by(title="[SB] ДЗ: Циклы и списки Python").first()

            if existing_active is None:
                existing_active = Assignment(
                    title="[SB] ДЗ: Циклы и списки Python",
                    description="Активная работа с 3 реальными заданиями и Python-кодом.",
                    assignment_type="homework",
                    deadline=now + timedelta(days=3),
                    hide_before_start=False,
                    hard_deadline=False,
                    created_by_id=primary_tutor.id,
                    is_active=True,
                )
                db.session.add(existing_active)
                db.session.flush()
            sub_active = Submission.query.filter_by(assignment_id=existing_active.assignment_id, student_id=students_list[1].student_id).first()
            if sub_active is None:
                sub_active = Submission(
                    assignment_id=existing_active.assignment_id,
                    student_id=students_list[1].student_id,
                    status="ASSIGNED",
                    assigned_at=now,
                    is_late=False,
                )
                db.session.add(sub_active)
                db.session.flush()
            _attach_tasks_to_assignment(existing_active, sub_active, tasks, with_answers=False)

            if existing_review is None:
                existing_review = Assignment(
                    title="[SB] ДЗ: На проверке (для теста TG)",
                    description="Сданная работа с 3 реальными заданиями и ответами ученика — проверьте её, чтобы мгновенно увидеть перехваченное TG-уведомление.",
                    assignment_type="homework",
                    deadline=now + timedelta(days=1),
                    hide_before_start=False,
                    hard_deadline=False,
                    created_by_id=primary_tutor.id,
                    is_active=True,
                )
                db.session.add(existing_review)
                db.session.flush()
            sub_review = Submission.query.filter_by(assignment_id=existing_review.assignment_id, student_id=students_list[0].student_id).first()
            if sub_review is None:
                sub_review = Submission(
                    assignment_id=existing_review.assignment_id,
                    student_id=students_list[0].student_id,
                    status="SUBMITTED",
                    assigned_at=now - timedelta(hours=4),
                    submitted_at=now - timedelta(minutes=20),
                    is_late=False,
                )
                db.session.add(sub_review)
                db.session.flush()
            _attach_tasks_to_assignment(existing_review, sub_review, tasks, with_answers=True)

    db.session.commit()
    return {
        "accounts": list(users.keys()),
        "count": len(users),
        "students_count": len(students_list),
        "tasks_count": len(tasks),
    }


def _get_baseline_pair() -> tuple[User, User, Student]:
    seed_sandbox_baseline()
    teacher = User.query.filter_by(username="sb_teacher_1").first()
    student_user = User.query.filter_by(username="sb_student_1").first()
    student = Student.query.filter_by(user_id=student_user.id).first()
    return teacher, student_user, student


def create_live_lesson_scenario() -> dict[str, Any]:
    """Create an active live lesson using the REAL Flask route /lesson/<id>/classroom."""
    _assert_sandbox_allowed()
    teacher, student_user, student = _get_baseline_pair()
    creator = User.query.filter_by(username="creator").first()
    actor_teacher = creator or teacher
    lesson = Lesson(
        student_id=student.student_id,
        teacher_id=actor_teacher.id,
        subject="Информатика (Sandbox)",
        lesson_type="regular",
        lesson_date=_utcnow(),
        duration=60,
        status="in_progress",
        topic="[SB] Живой урок: Графы и Python",
        notes="# Стартовый Python-код для теста комнаты\nprint('Hello, BooStudy Sandbox!')\n",
    )
    if hasattr(lesson, "lesson_format"):
        lesson.lesson_format = "online"
    db.session.add(lesson)
    db.session.commit()

    room_url = f"/lesson/{lesson.lesson_id}/classroom"
    try:
        from app.telegram.notification_templates import render_telegram_notification
        tg_text, tg_markup = render_telegram_notification(
            user_id=student_user.id,
            kind="lesson_started_student",
            title="Урок начался",
            link_url=room_url,
            meta={
                "lesson_id": lesson.lesson_id,
                "topic": lesson.topic,
                "subject": lesson.subject,
                "teacher_name": getattr(actor_teacher, "full_name", None) or actor_teacher.username,
                "recipient_role": "student",
            },
        )
    except Exception:
        tg_text = f"<b>Урок начался</b>\nТема: {lesson.topic}"
        tg_markup = {"inline_keyboard": [[{"text": "Открыть урок", "url": room_url}]]}
    target_chat = getattr(student_user, "telegram_chat_id", None) or student_user.id
    raw_pld = {"chat_id": target_chat, "text": tg_text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if tg_markup:
        raw_pld["reply_markup"] = tg_markup
    record_sandbox_tg_message(
        chat_id=target_chat,
        text=tg_text,
        reply_markup=tg_markup,
        method="sendMessage",
        parse_mode="HTML",
        raw_payload=raw_pld,
        event_kind="lesson_started_student",
    )

    return {
        "scenario": "live_lesson",
        "lesson_id": lesson.lesson_id,
        "topic": lesson.topic,
        "url": room_url,
        "open_url": room_url,
        "message": f"Создан живой урок #{lesson.lesson_id}",
    }


def create_homework_edge_cases_scenario() -> dict[str, Any]:
    """Create 4 homework assignments covering all edge cases + 1 pending review submission WITH real tasks."""
    _assert_sandbox_allowed()
    teacher, student_user, student = _get_baseline_pair()
    creator = User.query.filter_by(username="creator").first()
    actor_teacher = creator or teacher
    tasks = _ensure_sample_tasks(creator_id=actor_teacher.id)
    now = _utcnow()

    specs = [
        {"title": "[SB] ДЗ #1: Обычная активная работа", "description": "Стандартная работа с 3 заданиями.", "deadline": now + timedelta(days=2), "hide_before_start": False, "hard_deadline": False, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #2: Без дедлайна", "description": "Крайний случай: deadline = NULL.", "deadline": None, "hide_before_start": False, "hard_deadline": False, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #3: Скрыто до «Начать»", "description": "Условие скрыто до нажатия кнопки старта.", "deadline": now + timedelta(days=1), "hide_before_start": True, "hard_deadline": True, "sub_status": "ASSIGNED"},
        {"title": "[SB] ДЗ #4: Просроченный дедлайн", "description": "Дедлайн уже в прошлом (просрочено на 2 дня).", "deadline": now - timedelta(days=2), "hide_before_start": False, "hard_deadline": True, "sub_status": "ASSIGNED", "force_late": True},
        {"title": "[SB] ДЗ #5: На проверке с ответами", "description": "Сданная работа для проверки в BooStudy OS v3.", "deadline": now + timedelta(hours=12), "hide_before_start": False, "hard_deadline": False, "sub_status": "SUBMITTED"},
    ]

    created_ids: list[int] = []
    created_items: list[dict[str, str]] = []
    review_sub_id: int | None = None
    with sandbox_bypass_exposure():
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
                assigned_at=now - timedelta(days=3) if sp.get("force_late") else now,
                submitted_at=now if sp["sub_status"] == "SUBMITTED" else None,
                is_late=bool(sp.get("force_late") or (sp["deadline"] is not None and sp["deadline"] < now)),
            )
            db.session.add(sub)
            db.session.flush()
            _attach_tasks_to_assignment(a, sub, _ensure_sample_tasks(creator_id=actor_teacher.id, count=3, fresh=True), with_answers=(sp["sub_status"] == "SUBMITTED"))
            item_url = f"/submissions/{sub.submission_id}/grade" if sp["sub_status"] == "SUBMITTED" else f"/submissions/{sub.submission_id}"
            created_items.append({"title": sp["title"], "status": sp["sub_status"], "url": item_url})
            if sp["sub_status"] == "SUBMITTED":
                review_sub_id = sub.submission_id
            created_ids.append(a.assignment_id)

    db.session.commit()
    open_url = f"/submissions/{review_sub_id}/grade" if review_sub_id else "/assignments"
    try:
        from app.telegram.notification_templates import render_telegram_notification
        tg_text, tg_markup = render_telegram_notification(
            user_id=actor_teacher.id,
            kind="homework_submitted",
            title="[SB] ДЗ #5: На проверке с ответами",
            link_url=open_url,
            meta={
                "assignment_title": "[SB] ДЗ #5: На проверке с ответами",
                "student_name": getattr(student_user, "full_name", None) or student_user.username or "Алексей Смирнов",
                "submission_id": review_sub_id,
                "recipient_role": "teacher",
            },
        )
    except Exception:
        tg_text = "<b>Работа сдана на проверку</b>\n[SB] ДЗ #5: На проверке с ответами"
        tg_markup = {"inline_keyboard": [[{"text": "Проверить работу", "url": open_url}]]}
    target_chat = getattr(actor_teacher, "telegram_chat_id", None) or actor_teacher.id
    raw_pld = {"chat_id": target_chat, "text": tg_text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if tg_markup:
        raw_pld["reply_markup"] = tg_markup
    record_sandbox_tg_message(
        chat_id=target_chat,
        text=tg_text,
        reply_markup=tg_markup,
        method="sendMessage",
        parse_mode="HTML",
        raw_payload=raw_pld,
        event_kind="homework_submitted",
    )
    return {
        "scenario": "homework_pack",
        "assignment_ids": created_ids,
        "count": len(created_ids),
        "items": created_items,
        "url": open_url,
        "open_url": open_url,
        "message": f"Создано {len(created_ids)} работ (4 крайних случая + 1 на проверке с 3 задачами)",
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

    parent_user = User.query.filter_by(username="sb_parent_1").first()
    if parent_user:
        db.session.add(FamilyTie(parent_id=parent_user.id, student_id=student_user.id, is_confirmed=True))

    admin_user = User.query.filter_by(username="sb_admin_1").first() or parent_user
    ref = ReferralCode(
        code=f"SB-{suffix.upper()}",
        creator_id=admin_user.id if admin_user else None,
        usage_limit=5,
        usage_count=0,
        is_active=True,
        note="Sandbox scenario referral code",
    )
    db.session.add(ref)
    db.session.commit()

    open_url = "/admin/users"
    try:
        from app.telegram.notification_templates import render_telegram_notification
        tg_text, tg_markup = render_telegram_notification(
            user_id=admin_user.id if admin_user else 1,
            kind="admin_alert",
            title="Новая заявка на регистрацию",
            body=f"Пользователь: {pending_user.username}\nРеф-код: {ref.code}",
            link_url=open_url,
            meta={"recipient_role": "admin"},
        )
    except Exception:
        tg_text = (
            "<b>Новая заявка на регистрацию</b>\n"
            f"Пользователь: {pending_user.username}\n"
            f"Реф-код: <code>{ref.code}</code>"
        )
        tg_markup = {"inline_keyboard": [[{"text": "Открыть пользователей", "url": open_url}]]}
    target_chat = getattr(admin_user, "telegram_chat_id", None) or (admin_user.id if admin_user else 900001091)
    raw_pld = {"chat_id": target_chat, "text": tg_text, "parse_mode": "HTML", "disable_web_page_preview": True}
    if tg_markup:
        raw_pld["reply_markup"] = tg_markup
    record_sandbox_tg_message(
        chat_id=target_chat,
        text=tg_text,
        reply_markup=tg_markup,
        method="sendMessage",
        parse_mode="HTML",
        raw_payload=raw_pld,
        event_kind="admin_alert",
    )

    return {
        "scenario": "pending_and_parent",
        "pending_username": pending_user.username,
        "zero_balance_student": student_user.username,
        "referral_code": ref.code,
        "url": open_url,
        "open_url": open_url,
        "message": f"Созданы заявка {pending_user.username}, реф-код {ref.code} и связка Родитель↔Ученик",
    }


def shift_sandbox_dates(
    action: str | None = None,
    *,
    entity_type: str | None = None,
    entity_id: int | None = None,
    amount: int | None = None,
    unit: str | None = None,
    direction: int = 1,
    set_iso: str | None = None,
) -> dict[str, Any]:
    """Flexible Time-Travel: presets, arbitrary +/- amount (min/hour/day), or exact datetime."""
    _assert_sandbox_allowed()
    now = _utcnow()
    delta_map = {
        "-1d": timedelta(days=-1),
        "-1h": timedelta(hours=-1),
        "+1h": timedelta(hours=1),
        "+1d": timedelta(days=1),
    }

    custom_delta: timedelta | None = None
    exact_dt: datetime | None = None
    if set_iso:
        parsed = datetime.fromisoformat(str(set_iso).replace("Z", "+00:00"))
        exact_dt = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    elif amount is not None and unit:
        amt = abs(int(amount)) * (-1 if int(direction) < 0 else 1)
        if unit == "min":
            custom_delta = timedelta(minutes=amt)
        elif unit == "hour":
            custom_delta = timedelta(hours=amt)
        elif unit == "day":
            custom_delta = timedelta(days=amt)
        else:
            raise ValueError(f"Unsupported unit: {unit}")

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

    def _compute(current_dt: datetime | None) -> datetime:
        if exact_dt is not None:
            return exact_dt
        if action == "overdue_now":
            return now - timedelta(minutes=10)
        base_dt = current_dt if current_dt is not None else now
        base_dt = base_dt if base_dt.tzinfo else base_dt.replace(tzinfo=timezone.utc)
        if custom_delta is not None:
            return base_dt + custom_delta
        if action in delta_map:
            return base_dt + delta_map[action]
        return base_dt

    updated_assignments = 0
    updated_lessons = 0
    new_iso = None

    for a in sb_assignments:
        a.deadline = _compute(a.deadline)
        updated_assignments += 1
        new_iso = a.deadline.isoformat()
        try:
            from app.realtime.events import emit_assignment_event
            emit_assignment_event('assignment.updated', a, extra_payload={'source': 'sandbox_time_travel'})
        except Exception:
            pass

    for l in sb_lessons:
        l.lesson_date = _compute(l.lesson_date)
        updated_lessons += 1
        new_iso = l.lesson_date.isoformat()
        try:
            from app.realtime.events import emit_lesson_event
            emit_lesson_event('schedule.lesson_updated', l, extra_payload={'source': 'sandbox_time_travel'})
        except Exception:
            pass

    db.session.commit()
    return {
        "action": action or ("set_exact" if exact_dt else f"{direction:+d}{amount}{unit}"),
        "updated_assignments": updated_assignments,
        "updated_lessons": updated_lessons,
        "new_date": new_iso,
        "message": f"Срок обновлён (ДЗ={updated_assignments}, уроков={updated_lessons})",
    }


def reset_sandbox_data() -> dict[str, Any]:
    """Reset sandbox operational data back to clean baseline. Never touches QA TestCase/BugReport."""
    _assert_sandbox_allowed()
    sb_assign_ids = db.session.query(Assignment.assignment_id).filter(Assignment.title.like("[SB]%"))
    sb_sub_ids = db.session.query(Submission.submission_id).filter(Submission.assignment_id.in_(sb_assign_ids))
    # Remove dependent rows safely in Postgres FK order
    from sqlalchemy import text as _sql_text
    for tbl in ("SubmissionAttempts", "SubmissionComments", "GradebookEntries", "StudentTaskSeen"):
        try:
            with db.session.begin_nested():
                if tbl == "StudentTaskSeen":
                    # Wipe ALL task exposure cooldowns inside the isolated sandbox DB
                    db.session.execute(_sql_text('DELETE FROM "StudentTaskSeen"'))
                else:
                    db.session.execute(_sql_text(f'DELETE FROM "{tbl}" WHERE submission_id IN (SELECT submission_id FROM "Submissions" WHERE assignment_id IN (SELECT assignment_id FROM "Assignments" WHERE title LIKE :p))'), {"p": "[SB]%"})
        except Exception:
            pass
    Answer.query.filter(Answer.submission_id.in_(sb_sub_ids)).delete(synchronize_session=False)
    AssignmentTask.query.filter(AssignmentTask.assignment_id.in_(sb_assign_ids)).delete(synchronize_session=False)
    del_subs = Submission.query.filter(Submission.assignment_id.in_(sb_assign_ids)).delete(synchronize_session=False)
    del_assign = Assignment.query.filter(Assignment.title.like("[SB]%")).delete(synchronize_session=False)
    del_lessons = Lesson.query.filter(Lesson.topic.like("[SB]%")).delete(synchronize_session=False)
    del_refs = ReferralCode.query.filter(ReferralCode.code.like("SB-%")).delete(synchronize_session=False)

    gen_users = User.query.filter(User.username.like("sb_gen_%")).all()
    del_users = 0
    for u in gen_users:
        FamilyTie.query.filter((FamilyTie.parent_id == u.id) | (FamilyTie.student_id == u.id)).delete(synchronize_session=False)
        Student.query.filter_by(user_id=u.id).delete(synchronize_session=False)
        UserProfile.query.filter_by(user_id=u.id).delete(synchronize_session=False)
        db.session.delete(u)
        del_users += 1

    db.session.commit()
    with sandbox_bypass_exposure():
        seed = seed_sandbox_baseline()
    # Clear TG outbox only after DB reset + re-seed fully succeed
    del_tg = clear_sandbox_tg_messages()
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


def reopen_submission_attempt(submission_id: int) -> dict[str, Any]:
    """Reopen a submitted/graded/returned homework back to IN_PROGRESS for repeated testing."""
    _assert_sandbox_allowed()
    sub = db.session.get(Submission, int(submission_id))
    if not sub:
        raise LookupError(f"Submission #{submission_id} not found")
    sub.status = "IN_PROGRESS"
    sub.submitted_at = None
    sub.graded_at = None
    sub.results_published_at = None
    sub.total_score = None
    sub.percentage = None
    sub.is_late = False
    for ans in Answer.query.filter_by(submission_id=sub.submission_id).all():
        ans.reviewed_at = None
        ans.needs_revision = False
    try:
        from app.realtime.events import emit_submission_event
        emit_submission_event('submission.returned', sub, extra_payload={'source': 'sandbox_reopen'})
    except Exception:
        pass
    db.session.commit()
    return {
        "submission_id": sub.submission_id,
        "status": sub.status,
        "url": f"/submissions/{sub.submission_id}",
        "message": f"Попытка ДЗ #{sub.submission_id} сброшена — работа снова в статусе IN_PROGRESS.",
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
