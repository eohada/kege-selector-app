"""Reproducible synthetic QA acceptance profile seeder for BooStudy.

Creates and maintains two primary acceptance accounts (Teacher + Student) plus a
realistic cohort of synthetic pool students so two manual testers can verify the
full platform end-to-end without touching production analytics or real users.

NEVER invoked automatically on app startup. Must be run explicitly via CLI.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_

from app.models import (
    AnalyticsEvent,
    Answer,
    Assignment,
    AssignmentTask,
    AuditLog,
    Course,
    CourseTaskTemplate,
    Enrollment,
    GradebookEntry,
    GroupStudent,
    KnowledgeNode,
    LearningTrajectory,
    Lesson,
    LessonTask,
    RecurringLessonSlot,
    RecurringSlotException,
    ReminderDelivery,
    ReminderOutbox,
    ReminderSchedule,
    SchoolGroup,
    Student,
    StudentCourseEnrollment,
    StudentDiagnosticCheckpoint,
    StudentLearningPlanItem,
    StudentTaskSeen,
    StudentTaskStatistics,
    StudentTheoryState,
    Subject,
    Submission,
    Tasks,
    TeacherScheduleException,
    TeacherStudent,
    TeacherWeeklyAvailability,
    TheoryBlock,
    TheoryGroup,
    TimeSpaceReminderPreference,
    Topic,
    TrajectoryModule,
    User,
    UserAchievement,
    UserConsent,
    UserMastery,
    UserNotification,
    UserProfile,
    UserTaskMMR,
    db,
    moscow_now,
)
from app.timespace.models import (
    PersonalCalendar,
    PersonalEvent,
    PersonalEventSeries,
    PersonalTask,
    PlannedTaskBlock,
    StudySession,
)
from app.timespace.reminder_engine import enqueue_outbox, process_reminders
from app.utils.achievement_service import (
    check_and_grant_dynamic_achievements,
    process_achievement_event,
)
from app.utils.streak_service import set_student_streak, set_student_weekly_streak
from app.utils.timezone import parse_local_to_utc, to_utc_instant, utc_now
from app.utils.xp_service import recalculate_student_xp


TEACHER_USERNAME = "qa_accept_teacher"
STUDENT_USERNAME = "qa_accept_student"
POOL_PREFIX = "qa_accept_pool_"
SYNTHETIC_DOMAIN = "qa.example.invalid"
ALLOWED_ENVS = {"local", "qa", "staging", "production"}
DEFAULT_TZ = "Europe/Moscow"

POOL_ROSTER: list[dict[str, Any]] = [
    {"slug": "01", "name": "Милана Орлова", "subject": "Информатика", "cat": "ЕГЭ", "cls": 11, "tz": "Europe/Moscow", "score": 88, "mode": "regular"},
    {"slug": "02", "name": "Даниил Громов", "subject": "Математика", "cat": "ЕГЭ", "cls": 11, "tz": "Asia/Tomsk", "score": 84, "mode": "regular"},
    {"slug": "03", "name": "София Мельник", "subject": "Информатика", "cat": "ОГЭ", "cls": 9, "tz": "Europe/Moscow", "score": 78, "mode": "regular"},
    {"slug": "04", "name": "Тимур Ахметов", "subject": "Информатика", "cat": "ЕГЭ", "cls": 11, "tz": "Asia/Yekaterinburg", "score": 90, "mode": "regular"},
    {"slug": "05", "name": "Ксения Лебедева", "subject": "Python", "cat": "Python", "cls": 10, "tz": "Europe/Kaliningrad", "score": 82, "mode": "adhoc"},
    {"slug": "06", "name": "Егор Морозов", "subject": "Физика", "cat": "ЕГЭ", "cls": 11, "tz": "Asia/Novosibirsk", "score": 74, "mode": "adhoc"},
    {"slug": "07", "name": "Валерия Чижова", "subject": "Информатика", "cat": "ЕГЭ", "cls": 11, "tz": "Europe/Moscow", "score": 71, "mode": "adhoc"},
    {"slug": "08", "name": "Никита Панин", "subject": "Математика", "cat": "ОГЭ", "cls": 9, "tz": "Europe/Samara", "score": 79, "mode": "adhoc"},
    {"slug": "09", "name": "Алиса Крылова", "subject": "Информатика", "cat": "Олимпиады", "cls": 10, "tz": "Asia/Krasnoyarsk", "score": 95, "mode": "adhoc"},
    {"slug": "10", "name": "Матвей Титов", "subject": "Python", "cat": "Python", "cls": 8, "tz": "Europe/Moscow", "score": 76, "mode": "adhoc"},
    {"slug": "11", "name": "Полина Егорова", "subject": "Информатика", "cat": "ЕГЭ", "cls": 11, "tz": "Asia/Irkutsk", "score": 83, "mode": "adhoc"},
    {"slug": "12", "name": "Кирилл Зайцев", "subject": "Математика", "cat": "ЕГЭ", "cls": 11, "tz": "Europe/Moscow", "score": 68, "mode": "adhoc"},
    {"slug": "13", "name": "Виктория Савина", "subject": "Информатика", "cat": "ЕГЭ", "cls": 10, "tz": "Asia/Vladivostok", "score": 86, "mode": "adhoc"},
    {"slug": "14", "name": "Илья Белов", "subject": "Физика", "cat": "ОГЭ", "cls": 9, "tz": "Europe/Moscow", "score": 75, "mode": "adhoc"},
    {"slug": "15", "name": "Дарья Котова", "subject": "Информатика", "cat": "ЕГЭ", "cls": 11, "tz": "Asia/Omsk", "score": 89, "mode": "adhoc"},
]
POOL_USERNAMES = [f"{POOL_PREFIX}{row['slug']}" for row in POOL_ROSTER]


class QASeedSafetyError(RuntimeError):
    """Raised when environment or credential policy blocks an unsafe operation."""


def assert_qa_namespace_is_safe() -> None:
    """Refuse to take over any existing account that is not already marked as QA."""
    expected = {
        TEACHER_USERNAME: (f"qa.accept.teacher@{SYNTHETIC_DOMAIN}", "tutor"),
        STUDENT_USERNAME: (f"qa.accept.student@{SYNTHETIC_DOMAIN}", "student"),
    }
    expected.update({
        name: (f"qa.pool.{row['slug']}@{SYNTHETIC_DOMAIN}", "student")
        for name, row in zip(POOL_USERNAMES, POOL_ROSTER)
    })
    usernames = list(expected)
    emails = [email for email, _role in expected.values()]
    existing = User.query.filter(or_(User.username.in_(usernames), User.email.in_(emails))).all()
    for user in existing:
        identity = expected.get(user.username)
        if (
            identity is None
            or user.email != identity[0]
            or user.role != identity[1]
            or not user.is_qa_pool
            or user.is_demo_user
        ):
            raise QASeedSafetyError(
                "A reserved QA username or email is already owned by an account without the expected QA markers."
            )
        email_owner = next((name for name, (email, _role) in expected.items() if email == user.email), None)
        if email_owner != user.username or user.is_admin():
            raise QASeedSafetyError("A reserved QA identity has an unexpected owner or elevated role.")


@dataclass
class QACredentials:
    teacher_username: str
    teacher_password: str
    student_username: str
    student_password: str
    pool_password: str
    generated: bool = False


def ensure_safe_environment(
    target_env: str,
    *,
    runtime_env: str | None = None,
    allow_production_qa: bool = False,
) -> str:
    """Validate target environment and prevent unguarded production mutations."""
    normalized = (target_env or "local").strip().lower()
    if normalized not in ALLOWED_ENVS:
        raise QASeedSafetyError(f"Unsupported --env '{target_env}'. Allowed: {sorted(ALLOWED_ENVS)}")

    detected = (runtime_env or "local").strip().lower()
    if detected in {"prod", "production"} and normalized != "production":
        raise QASeedSafetyError(
            f"Runtime ENVIRONMENT={detected!r} does not match --env={normalized!r}. Pass --env production explicitly."
        )
    if (normalized == "production" or detected in {"prod", "production"}) and not allow_production_qa:
        raise QASeedSafetyError(
            "Refusing to mutate production database without explicit --allow-production-qa confirmation."
        )
    return normalized


def _validate_password_strength(pw: str, *, target_env: str, label: str) -> str:
    pw_clean = (pw or "").strip()
    if len(pw_clean) < 10:
        raise QASeedSafetyError(f"{label} password must be at least 10 characters.")
    if target_env != "local" and len(pw_clean) < 14:
        raise QASeedSafetyError(f"In non-local '{target_env}' environment, {label} password must be >= 14 characters.")
    if target_env != "local" and "syntheticqa" in pw_clean.lower():
        raise QASeedSafetyError(f"Refusing known local fixture password pattern in '{target_env}'.")
    return pw_clean


def resolve_credentials(
    *,
    target_env: str,
    teacher_password: str | None = None,
    student_password: str | None = None,
    pool_password: str | None = None,
    generate_passwords: bool = False,
) -> QACredentials:
    """Resolve distinct credentials from explicit arguments/env or CSPRNG generation."""
    if generate_passwords:
        t_pw = f"QaT-{secrets.token_urlsafe(14)}"
        s_pw = f"QaS-{secrets.token_urlsafe(14)}"
        p_pw = f"QaP-{secrets.token_urlsafe(14)}"
        return QACredentials(TEACHER_USERNAME, t_pw, STUDENT_USERNAME, s_pw, p_pw, generated=True)

    t_pw = _validate_password_strength(teacher_password or "", target_env=target_env, label="Teacher")
    s_pw = _validate_password_strength(student_password or "", target_env=target_env, label="Student")
    if t_pw == s_pw and target_env != "local":
        raise QASeedSafetyError("Teacher and Student passwords must be distinct in non-local environments.")
    p_pw = (pool_password or f"QaP-{secrets.token_urlsafe(14)}").strip()
    return QACredentials(TEACHER_USERNAME, t_pw, STUDENT_USERNAME, s_pw, p_pw, generated=False)


def _today_msk() -> date:
    return utc_now().astimezone(ZoneInfo(DEFAULT_TZ)).date()


def _dt_msk(day: date, hhmm: str) -> datetime:
    return parse_local_to_utc(day.isoformat(), hhmm, DEFAULT_TZ)


def _idemp(key: str) -> str:
    return key if len(key) <= 78 else hashlib.sha256(key.encode("utf-8")).hexdigest()[:64]


def _get_or_create_user(
    username: str,
    email: str,
    role: str,
    full_name: str,
    tz: str,
    password: str | None,
    *,
    is_qa_pool: bool,
) -> User:
    user = User.query.filter_by(username=username).first()
    first_name, *rest = full_name.split(" ", 1)
    last_name = rest[0] if rest else ""
    if user is None:
        user = User(
            username=username,
            email=email,
            role=role,
            is_active=True,
            timezone_mode="manual",
            timezone_iana=tz,
            is_qa_pool=is_qa_pool,
            is_demo_user=False,
        )
        if password:
            user.set_password(password)
        else:
            user.set_password(secrets.token_urlsafe(18))
        db.session.add(user)
        db.session.flush()
    else:
        user.role = role
        user.is_active = True
        user.timezone_mode = "manual"
        user.timezone_iana = tz
        user.is_qa_pool = is_qa_pool
        user.is_demo_user = False
        if password:
            user.set_password(password)

    profile = UserProfile.query.filter_by(user_id=user.id).first()
    if profile is None:
        profile = UserProfile(
            user_id=user.id,
            first_name=first_name,
            last_name=last_name,
            timezone=tz,
            profile_onboarding_completed_at=moscow_now(),
            telegram_notifications_enabled=False,
            tg_notify_lesson_reminder=False,
            tg_notify_homework_checked=False,
            tg_notify_homework_returned=False,
            tg_notify_lesson_scheduled=False,
        )
        db.session.add(profile)
    else:
        profile.first_name = first_name
        profile.last_name = last_name
        profile.timezone = tz
        if not profile.profile_onboarding_completed_at:
            profile.profile_onboarding_completed_at = moscow_now()

    for doc_key in ("offer", "privacy", "consent", "pd_consent", "analytics"):
        exists = UserConsent.query.filter_by(user_id=user.id, document_key=doc_key).first()
        if not exists:
            db.session.add(
                UserConsent(
                    user_id=user.id,
                    document_key=doc_key,
                    version="qa-seed-2026",
                    user_agent="BooStudy-QA-Seed",
                )
            )
    db.session.flush()
    return user


def _link_teacher_student(teacher: User, student_user: User, student: Student, subject: str) -> None:
    if not TeacherStudent.query.filter_by(teacher_id=teacher.id, student_id=student_user.id).first():
        db.session.add(TeacherStudent(teacher_id=teacher.id, student_id=student_user.id, status="active"))
    if not Enrollment.query.filter_by(student_id=student_user.id, tutor_id=teacher.id, subject=subject).first():
        db.session.add(Enrollment(student_id=student_user.id, tutor_id=teacher.id, subject=subject, status="active"))
    if student.mentor_id != teacher.id:
        student.mentor_id = teacher.id


def _ensure_curriculum(teacher: User) -> dict[str, Any]:
    """Ensure deterministic QA ExamCourse, Subject, KnowledgeNodes, Topics, Tasks and TheoryBlocks exist."""
    course = Course.query.filter_by(slug="qa-ege-inf").first()
    if not course:
        course = Course(title="ЕГЭ Информатика (QA Приёмка)", slug="qa-ege-inf", is_active=True)
        db.session.add(course)
        db.session.flush()

    subject = Subject.query.filter_by(slug="qa-inf").first()
    if not subject:
        subject = Subject(slug="qa-inf", name="Информатика КЕГЭ")
        db.session.add(subject)
        db.session.flush()

    topics_map: dict[str, Topic] = {}
    nodes_map: dict[int, KnowledgeNode] = {}
    spec_items = [
        (2, "Алгебра логики", "QA_LOGIC_02", "Логические выражения и таблицы истинности", "12"),
        (8, "Комбинаторика", "QA_COMB_08", "Подсчёт слов и перестановки на Python", "256"),
        (15, "Координатная логика", "QA_SEG_15", "Отрезки и делимость в задании №15", "42"),
        (16, "Рекурсия и кэш", "QA_REC_16", "Рекурсивные функции и мемоизация", "1024"),
        (17, "Числовые файлы", "QA_ARR_17", "Обработка последовательностей в файле №17", "8450"),
        (19, "Теория игр", "QA_GAME_19", "Поиск выигрышной стратегии (19–21)", "21"),
        (24, "Обработка строк", "QA_STR_24", "Двух-указательный разбор строк №24", "18"),
        (26, "Жадные алгоритмы", "QA_SORT_26", "Сортировка и распределение контейнеров №26", "312"),
        (27, "Кластеры и суммы", "QA_OPT_27", "Оптимальная подпоследовательность №27", "90412"),
    ]
    tasks: dict[int, Tasks] = {}
    task_variants: dict[int, list[Tasks]] = {}
    for num, t_name, code, title, ans in spec_items:
        topic = Topic.query.filter_by(name=t_name).first()
        if not topic:
            topic = Topic(name=t_name, description=f"Тематический блок: {title}")
            db.session.add(topic)
            db.session.flush()
        topics_map[t_name] = topic

        node = KnowledgeNode.query.filter_by(subject_id=subject.id, code=code).first()
        if not node:
            node = KnowledgeNode(
                subject_id=subject.id,
                name=t_name,
                code=code,
                base_rating=1050 + num * 12,
                exam_points=2 if num >= 26 else 1,
                complexity_tier="hard" if num >= 24 else ("standard" if num >= 15 else "base"),
            )
            db.session.add(node)
            db.session.flush()
        nodes_map[num] = node

        if not CourseTaskTemplate.query.filter_by(course_id=course.id, task_number=num).first():
            db.session.add(
                CourseTaskTemplate(
                    course_id=course.id,
                    task_number=num,
                    max_primary_score=2 if num >= 26 else 1,
                    requires_manual_review=(num >= 24),
                    description=title,
                )
            )

        task_variants[num] = []
        for var_idx in range(6):
            s_key = f"qa_acc_task_{num}" if var_idx == 0 else f"qa_acc_task_{num}_v{var_idx}"
            task = Tasks.query.filter_by(source_key=s_key).first()
            if not task:
                task = Tasks(
                    course_id=course.id,
                    bank_category="exam",
                    task_number=num,
                    source_key=s_key,
                    source_name="BooStudy QA Bank",
                    source_year=2026,
                    source_task_number=num,
                    exam_year=2026,
                    prototype_status="approved",
                    ingest_status="ready",
                    content_html=f"<p><strong>Задание №{num} ({t_name}, вариант {var_idx + 1}).</strong> {title}. Определите итоговое значение алгоритма на тестовом наборе QA.</p>",
                    answer=ans,
                    created_by_id=teacher.id,
                    knowledge_node_id=node.id,
                    difficulty_level=3 if num >= 24 else (2 if num >= 15 else 1),
                    hints=["Разбейте условие на шаги", "Проверьте граничные значения"],
                    bank_origin="manual",
                    starter_code="def solve():\n    # Решение задачи\n    pass\n",
                    answer_spec={"type": "short_answer", "prompt": "Введите число или строку ответа"},
                    is_active=True,
                    max_score=2 if num >= 26 else 1,
                )
                task.topics.append(topic)
                db.session.add(task)
                db.session.flush()
            task_variants[num].append(task)
        tasks[num] = task_variants[num][0]

    issued_cache: dict[int, set[int]] = {}

    def _alloc_task(student_id: int, num: int) -> Tasks:
        seen_set = issued_cache.get(student_id)
        if seen_set is None:
            seen_set = {row.task_id for row in StudentTaskSeen.query.filter_by(student_id=student_id).all()}
            issued_cache[student_id] = seen_set
        for cand in task_variants.get(num, []):
            if cand.task_id not in seen_set:
                seen_set.add(cand.task_id)
                return cand
        # Create an overflow synthetic variant if needed so uniqueness always holds
        idx = len(task_variants[num])
        s_key = f"qa_acc_task_{num}_v{idx}"
        cand = Tasks.query.filter_by(source_key=s_key).first()
        if not cand:
            base = tasks[num]
            cand = Tasks(
                course_id=course.id,
                bank_category="exam",
                task_number=num,
                source_key=s_key,
                source_name="BooStudy QA Bank",
                source_year=2026,
                source_task_number=num,
                exam_year=2026,
                prototype_status="approved",
                ingest_status="ready",
                content_html=f"<p><strong>Задание №{num} (вариант {idx + 1}).</strong> Дополнительный вариант для тестирования.</p>",
                answer=base.answer,
                created_by_id=teacher.id,
                knowledge_node_id=base.knowledge_node_id,
                difficulty_level=base.difficulty_level,
                bank_origin="manual",
                starter_code=base.starter_code,
                answer_spec=base.answer_spec,
                is_active=True,
                max_score=base.max_score,
            )
            db.session.add(cand)
            db.session.flush()
        task_variants[num].append(cand)
        seen_set.add(cand.task_id)
        return cand

    tgroup = TheoryGroup.query.filter_by(course_id=course.id, name="Алгоритмы и логика (QA)").first()
    if not tgroup:
        tgroup = TheoryGroup(
            course_id=course.id,
            name="Алгоритмы и логика (QA)",
            description="Конспекты для проверки раздела теории",
            position=1,
            created_by=teacher.id,
        )
        db.session.add(tgroup)
        db.session.flush()

    theory_blocks: list[TheoryBlock] = []
    for pos, (num, t_name, _code, title, _ans) in enumerate(spec_items[:5], start=1):
        tb = TheoryBlock.query.filter_by(course_id=course.id, task_number=num).first()
        if not tb:
            tb = TheoryBlock(
                course_id=course.id,
                group_id=tgroup.id,
                task_number=num,
                title=f"Теория №{num}: {t_name}",
                description=title,
                read_minutes=8 + pos * 2,
                position=pos,
                content=f"<h2>{t_name}</h2><p>{title}. Разбор ключевых формул, типовых ловушек и шаблонов на Python.</p><pre><code>for x in range(100):\n    if x % 2 == 0:\n        pass</code></pre>",
                author_id=teacher.id,
            )
            db.session.add(tb)
            db.session.flush()
        theory_blocks.append(tb)

    return {
        "course": course,
        "subject": subject,
        "topics": topics_map,
        "nodes": nodes_map,
        "tasks": tasks,
        "alloc_task": _alloc_task,
        "theory_blocks": theory_blocks,
    }


def _seed_availability_and_exceptions(teacher: User, today: date) -> dict[str, Any]:
    """Seed working schedule with lunch breaks, editable gaps, and exceptions."""
    existing = TeacherWeeklyAvailability.query.filter_by(teacher_id=teacher.id).count()
    if existing == 0:
        windows = [
            (0, "09:30", "13:00"), (0, "14:30", "20:30"),
            (1, "09:30", "13:00"), (1, "14:30", "20:30"),
            (2, "09:30", "13:00"), (2, "14:30", "20:30"),
            (3, "09:30", "13:00"), (3, "14:30", "20:30"),
            (4, "10:00", "13:00"), (4, "14:30", "19:30"),
            (5, "11:00", "16:00"),
        ]
        for wd, s_t, e_t in windows:
            db.session.add(TeacherWeeklyAvailability(teacher_id=teacher.id, weekday=wd, start_time=s_t, end_time=e_t, is_active=True))

    past_exc_date = today - timedelta(days=12)
    future_custom_date = today + timedelta(days=9)
    for exc_date, exc_type, s_t, e_t, reason in [
        (past_exc_date, "unavailable", None, None, "Методический день (QA история)"),
        (future_custom_date, "custom_hours", "15:00", "18:30", "Сокращённый день (QA график)"),
    ]:
        if not TeacherScheduleException.query.filter_by(teacher_id=teacher.id, exception_date=exc_date).first():
            db.session.add(
                TeacherScheduleException(
                    teacher_id=teacher.id,
                    exception_date=exc_date,
                    exception_type=exc_type,
                    start_time=s_t,
                    end_time=e_t,
                    reason=reason,
                )
            )
    db.session.flush()
    return {"past_exception": past_exc_date.isoformat(), "custom_hours_date": future_custom_date.isoformat()}


def _next_weekday(base_date: date, weekday: int) -> date:
    delta = (weekday - base_date.weekday()) % 7
    return base_date + timedelta(days=delta)


def _seed_lessons_and_series(
    teacher: User,
    main_student: Student,
    pool_students: list[Student],
    curr: dict[str, Any],
    today: date,
) -> dict[str, Any]:
    """Create trajectory, modules, recurring series, history, upcoming week, and named QA acceptance targets."""
    course = curr["course"]
    tasks = curr["tasks"]

    if not StudentCourseEnrollment.query.filter_by(student_id=main_student.student_id, course_id=course.id).first():
        db.session.add(StudentCourseEnrollment(student_id=main_student.student_id, course_id=course.id, is_active=True))

    traj = LearningTrajectory.query.filter_by(student_id=main_student.student_id, title="План ЕГЭ Информатика 90+ (QA)").first()
    if not traj:
        traj = LearningTrajectory(
            student_id=main_student.student_id,
            created_by_user_id=teacher.id,
            title="План ЕГЭ Информатика 90+ (QA)",
            subject="Информатика",
            description="Индивидуальная траектория подготовки с разбором сложных номеров №17, №24, №26, №27.",
            learning_goal="Выйти на стабильные 90+ баллов на пробниках до мая",
            expected_result="Уверенное решение задач повышенного уровня",
            exam_course_id=course.id,
            target_score=92,
            exam_date=today + timedelta(days=90),
            current_forecast=81,
            forecast_low=76,
            forecast_high=88,
            starting_forecast=64,
            lessons_per_week=2,
            lesson_duration_minutes=60,
            status="active",
        )
        db.session.add(traj)
        db.session.flush()

    modules: list[TrajectoryModule] = []
    for idx, (m_title, is_ctrl) in enumerate([
        ("Логика и базовый Python", False),
        ("Файлы №17 и строки №24", False),
        ("Теория игр №19–21", False),
        ("Контрольный модуль №26–27", True),
    ], start=1):
        mod = TrajectoryModule.query.filter_by(course_id=traj.course_id, title=m_title).first()
        if not mod:
            mod = TrajectoryModule(
                course_id=traj.course_id,
                title=m_title,
                description=f"Учебный модуль {idx}",
                learning_result="Закрепление типовых и сложных вариаций",
                order_index=idx,
                is_control_exam=is_ctrl,
            )
            db.session.add(mod)
            db.session.flush()
        modules.append(mod)

    # Learning plan items (planned, in_progress, done, failed)
    plan_specs = [
        ("Алгебра логики №2 и №15", "done", today - timedelta(days=28), 3, 80, 60),
        ("Рекурсия и мемоизация №16", "done", today - timedelta(days=14), 2, 240, 60),
        ("Обработка файлов №17", "in_progress", today + timedelta(days=3), 4, 400, 60),
        ("Динамическое программирование №27", "planned", today + timedelta(days=18), 5, 560, 60),
        ("Комбинаторика №8 (перепроверка ошибок)", "failed", today - timedelta(days=5), 4, 240, 180),
    ]
    for p_title, p_status, p_due, prio, px, py in plan_specs:
        if not StudentLearningPlanItem.query.filter_by(student_id=main_student.student_id, title=p_title).first():
            db.session.add(
                StudentLearningPlanItem(
                    student_id=main_student.student_id,
                    course_module_id=modules[1].module_id,
                    title=p_title,
                    status=p_status,
                    due_date=datetime.combine(p_due, dt_time(18, 0)),
                    priority=prio,
                    notes="Связано с планом подготовки QA",
                    x=px,
                    y=py,
                    created_by_user_id=teacher.id,
                )
            )

    if not StudentDiagnosticCheckpoint.query.filter_by(student_id=main_student.student_id, kind="baseline").first():
        db.session.add(
            StudentDiagnosticCheckpoint(
                student_id=main_student.student_id,
                created_by_user_id=teacher.id,
                kind="baseline",
                note="Входной срез: уверенный Python, просадка на №17 и №27",
                metrics={"score": 64, "accuracy": 68},
                problem_topics=["Числовые файлы", "Кластеры и суммы"],
                recommendations=["Решить 15 задач №17 на пары элементов", "Разобрать №27 префиксными суммами"],
                created_at=datetime.combine(today - timedelta(days=60), dt_time(12, 0)),
            )
        )
    if not StudentDiagnosticCheckpoint.query.filter_by(student_id=main_student.student_id, kind="checkpoint").first():
        db.session.add(
            StudentDiagnosticCheckpoint(
                student_id=main_student.student_id,
                created_by_user_id=teacher.id,
                kind="checkpoint",
                note="Промежуточный срез: рост +17 баллов за 2 месяца",
                metrics={"score": 81, "accuracy": 84},
                problem_topics=["Кластеры и суммы"],
                recommendations=["Закрепить двухуказательный метод на №24 и №27"],
                created_at=datetime.combine(today - timedelta(days=7), dt_time(12, 0)),
            )
        )

    # Pick explicit test days relative to today so future & free days NEVER collide
    # Avoid putting ad-hoc lessons on tomorrow_evening? Tomorrow = today + 1 has evening + conflict + cancel/restore targets.
    # Leave `free_day` (today + 3 if not Tue/Thu? Wait: let's reserve ANY non-series or skip slot on `free_day` so it has 0 lessons!)
    # Even simpler: pick `free_day = today + timedelta(days=3)` ONLY if we exclude its weekday or move series check, OR ensure `free_day` is a weekday without series:
    # We'll pick recurring weekdays dynamically or pick `free_day` explicitly as the next Friday/Sunday without recurring slots!
    # Recurring slots use: Mon(0)=pool0, Tue(1)=main, Wed(2)=pool1, Thu(3)=main2, Sat(5)=pool3 -> leaving **Friday (4)** & **Sunday (6)** 100% free of recurring series!
    free_day = _next_weekday(today + timedelta(days=1), 4)  # Nearest upcoming Friday (>= tomorrow)
    vacation_day = _next_weekday(today + timedelta(days=2), 0)  # Nearest Monday >= today+2 with >=2 lessons for vacation exception test
    tomorrow = today + timedelta(days=1)

    series_defs = [
        ("qa_series_main_tue", main_student, 1, "18:00", 60, "Информатика", "ЕГЭ: Алгоритмы №24–27"),
        ("qa_series_main_thu", main_student, 3, "19:00", 60, "Python", "Практикум Python и код"),
        ("qa_series_pool_mon", pool_students[0], 0, "16:00", 60, "Информатика", "ЕГЭ: Логика и таблицы"),
        ("qa_series_pool_wed", pool_students[1], 2, "15:00", 90, "Математика", "Параметры №18"),
        ("qa_series_pool_sat", pool_students[3], 5, "12:00", 60, "Информатика", "Олимпиадная информатика"),
    ]
    series_ids: list[int] = []
    for sid_key, st_obj, wd, hhmm, dur, subj, top in series_defs:
        slot = RecurringLessonSlot.query.filter_by(series_id=sid_key).first()
        if not slot:
            slot = RecurringLessonSlot(
                owner_user_id=teacher.id,
                student_id=st_obj.student_id,
                weekday=wd,
                time_hhmm=hhmm,
                duration=dur,
                lesson_type="regular",
                subject=subj,
                topic=top,
                start_date=today - timedelta(days=56),
                timezone=DEFAULT_TZ,
                fold_policy="earlier",
                series_id=sid_key,
                is_active=True,
            )
            db.session.add(slot)
            db.session.flush()
        series_ids.append(slot.slot_id)

        # Materialize past 56 days -> future 28 days (skipping free_day cleanly)
        d = _next_weekday(today - timedelta(days=56), wd)
        horizon = today + timedelta(days=28)
        while d <= horizon:
            if d != free_day:
                rec_key = f"slot_{slot.slot_id}_{d.strftime('%Y%m%d')}"
                if not Lesson.query.filter_by(recurrence_key=rec_key).first():
                    is_past = d < today
                    status = "completed" if is_past else "planned"
                    lesson_dt = _dt_msk(d, hhmm)
                    is_resched = False
                    # One rescheduled past/recent instance on main series, one skipped instance on pool
                    if sid_key == "qa_series_main_tue" and d == _next_weekday(today - timedelta(days=14), wd):
                        is_resched = True
                        lesson_dt = _dt_msk(d, "19:30")
                        if not RecurringSlotException.query.filter_by(slot_id=slot.slot_id, exception_date=d).first():
                            db.session.add(
                                RecurringSlotException(
                                    slot_id=slot.slot_id,
                                    exception_date=d,
                                    action="rescheduled",
                                    rescheduled_to=lesson_dt,
                                    reason="Школьная олимпиада (QA перенос)",
                                )
                            )
                    elif sid_key == "qa_series_pool_mon" and d == _next_weekday(today - timedelta(days=7), wd):
                        status = "cancelled"
                        if not RecurringSlotException.query.filter_by(slot_id=slot.slot_id, exception_date=d).first():
                            db.session.add(
                                RecurringSlotException(
                                    slot_id=slot.slot_id,
                                    exception_date=d,
                                    action="skip",
                                    reason="Ученик заболел (QA пропуск)",
                                )
                            )
                    l_obj = Lesson(
                        student_id=st_obj.student_id,
                        teacher_id=teacher.id,
                        subject=subj,
                        learning_trajectory_id=traj.course_id if st_obj.student_id == main_student.student_id else None,
                        course_module_id=modules[1].module_id if st_obj.student_id == main_student.student_id else None,
                        exam_course_id=course.id,
                        lesson_type="regular",
                        lesson_date=lesson_dt,
                        duration=dur,
                        status=status,
                        topic=f"{top} ({d.strftime('%d.%m')})",
                        lesson_format="Теория + Практика" if st_obj.student_id == main_student.student_id else "Практикум",
                        notes="Автогенерация регулярной серии QA.",
                        content=f"### {top}\n- Разбор теории\n- Решение задач №17 и №24\n- Вопросы и разбор ДЗ",
                        materials=[{"name": f"Конспект {d.strftime('%d.%m')}.pdf", "url": "/theory", "type": "link"}] if st_obj.student_id == main_student.student_id else None,
                        recurring_slot_id=slot.slot_id,
                        recurrence_key=rec_key,
                        is_rescheduled=is_resched,
                        slot_origin_date=d,
                    )
                    db.session.add(l_obj)
                    db.session.flush()
                    if is_resched:
                        db.session.add(
                            AuditLog(
                                user_id=teacher.id,
                                action="reschedule_recurring_instance",
                                entity="Lesson",
                                entity_id=l_obj.lesson_id,
                                status="success",
                                meta_data=json.dumps({"reason": "Школьная олимпиада (QA перенос)"}, ensure_ascii=False),
                            )
                        )
                    elif status == "cancelled":
                        db.session.add(
                            AuditLog(
                                user_id=teacher.id,
                                action="cancel_recurring_instance",
                                entity="Lesson",
                                entity_id=l_obj.lesson_id,
                                status="success",
                                meta_data=json.dumps({"new_status": "cancelled", "reason": "Ученик заболел (QA пропуск)"}, ensure_ascii=False),
                            )
                        )
            d += timedelta(days=7)

    # Ad-hoc historical lessons across the cohort (~36 more historical + completed/cancelled/rescheduled across 90 days)
    adhoc_created_ids: dict[str, int] = {}

    def _ensure_marker_lesson(
        marker_key: str,
        st_obj: Student,
        day_offset: int,
        hhmm: str,
        *,
        dur: int = 60,
        status: str = "planned",
        subject: str | None = None,
        topic: str = "",
        notes: str = "",
        reason: str | None = None,
        with_context: bool = False,
        exact_day: date | None = None,
    ) -> Lesson:
        existing = Lesson.query.filter_by(recurrence_key=marker_key).first()
        if existing:
            adhoc_created_ids[marker_key] = existing.lesson_id
            return existing
        target_day = exact_day or (today + timedelta(days=day_offset))
        lesson_dt = _dt_msk(target_day, hhmm)
        l_obj = Lesson(
            student_id=st_obj.student_id,
            teacher_id=teacher.id,
            subject=subject or (st_obj.category and "Информатика") or "Информатика",
            learning_trajectory_id=traj.course_id if (with_context or st_obj.student_id == main_student.student_id) else None,
            course_module_id=modules[1].module_id if (with_context or st_obj.student_id == main_student.student_id) else None,
            exam_course_id=course.id,
            lesson_type="regular",
            lesson_date=lesson_dt,
            duration=dur,
            status=status,
            topic=topic,
            lesson_format="Разбор ДЗ / Пробника" if with_context else "Практикум",
            studio_scenario="1. Разбор ошибок ДЗ (15 мин)\n2. Практика на доске (30 мин)\n3. Итоги и план (15 мин)" if with_context else None,
            notes=notes,
            content="### Учебный контекст урока\nРазбор заданий №17 и №24 с пошаговым кодом на Python." if with_context else None,
            materials=[
                {"name": "Шпаргалка по №17.md", "url": "/theory", "type": "theory"},
                {"name": "Доска занятия", "url": "/workspaces", "type": "workspace"},
            ] if with_context else None,
            recurrence_key=marker_key,
            is_rescheduled=(reason is not None and status != "cancelled"),
        )
        db.session.add(l_obj)
        db.session.flush()
        if with_context:
            for t_num, lt_status, corr in [(17, "pending", None), (24, "graded", True)]:
                t_obj = curr["alloc_task"](st_obj.student_id, t_num)
                if t_obj:
                    db.session.add(
                        LessonTask(
                            lesson_id=l_obj.lesson_id,
                            task_id=t_obj.task_id,
                            assignment_type="classwork",
                            is_visible_to_student=True,
                            status=lt_status,
                            submission_correct=corr,
                            student_answer=t_obj.answer if corr else None,
                            teacher_comment="Отлично разобрали на уроке!" if corr else None,
                        )
                    )
        if reason:
            act = "set_lesson_status" if status == "cancelled" else "reschedule_lesson"
            payload = {"reason": reason}
            if status == "cancelled":
                payload["new_status"] = "cancelled"
            db.session.add(
                AuditLog(
                    user_id=teacher.id,
                    action=act,
                    entity="Lesson",
                    entity_id=l_obj.lesson_id,
                    status="success",
                    meta_data=json.dumps(payload, ensure_ascii=False),
                )
            )
        adhoc_created_ids[marker_key] = l_obj.lesson_id
        return l_obj

    # Historical cohort spread (~34 lessons across pool + main student over past 85 days -> total historical >= 50)
    hist_slots = [("10:30", 60), ("13:00", 60), ("17:00", 60), ("19:30", 60)]
    for i in range(34):
        st_obj = main_student if i < 6 else pool_students[i % len(pool_students)]
        day_off = -(4 + i * 2)
        cand_day = today + timedelta(days=day_off)
        hhmm, dur = hist_slots[i % len(hist_slots)]
        st_status = "cancelled" if i in (5, 19) else "completed"
        reason = "Перенос по семейным обстоятельствам" if st_status == "cancelled" else ("Сдвиг времени по запросу ученика" if i in (3, 14) else None)
        _ensure_marker_lesson(
            f"qa_hist_{i:02d}",
            st_obj,
            day_off,
            hhmm,
            dur=dur,
            status=st_status,
            topic=f"Разбор блока #{(i % 9) + 1} ({st_obj.name.split()[0]})",
            notes=f"Историческое занятие #{i + 1} за последние 3 месяца.",
            reason=reason,
            with_context=(st_obj.student_id == main_student.student_id and i < 4),
            exact_day=cand_day,
        )

    # Upcoming 7–14 days cohort lessons (ensuring free_day remains 100% clean)
    upcoming_offsets = [2, 4, 6, 7, 8, 10, 11, 13, 15, 17, 20]
    for idx, off in enumerate(upcoming_offsets):
        cand_day = today + timedelta(days=off)
        if cand_day == free_day:
            cand_day += timedelta(days=1)
        st_obj = pool_students[(idx + 4) % len(pool_students)]
        hhmm = "10:00" if idx % 2 == 0 else "14:30"
        _ensure_marker_lesson(
            f"qa_up_pool_{idx:02d}",
            st_obj,
            off,
            hhmm,
            dur=60,
            status="planned",
            topic=f"Практикум {st_obj.name.split()[0]} — тема #{idx + 1}",
            notes="Плановое занятие пула для заполненности недели.",
            exact_day=cand_day,
        )

    # Named Manual Schedule Acceptance Targets (Section 4):
    # Ensure tomorrow isn't accidentally free_day (tomorrow is today+1, free_day is upcoming Friday; if today is Thu then tomorrow==Friday! So shift free_day +7 if tomorrow == free_day!)
    if free_day == tomorrow:
        free_day = free_day + timedelta(days=7)

    # 1. Evening lessons for scroll preservation (tomorrow 19:30 & 20:30, avoiding conflict with main thu/tue)
    _ensure_marker_lesson(
        "qa_target_evening_scroll_1", pool_students[4], 1, "19:30", dur=60,
        topic="[QA Скролл-тест] Вечернее занятие 19:30",
        notes="Перетащите это занятие после прокрутки сетки вниз.",
    )
    _ensure_marker_lesson(
        "qa_target_evening_scroll_2", main_student, 2, "20:00", dur=60,
        topic="[QA Скролл-тест] Позднее занятие 20:00",
        notes="Второе вечернее занятие для проверки сохранения скролла.",
        exact_day=(today + timedelta(days=2)) if (today + timedelta(days=2)) != free_day else (today + timedelta(days=3)),
    )
    # 2. Pair for conflict checks (tomorrow 15:00 pool + 16:30 main_student)
    _ensure_marker_lesson(
        "qa_target_conflict_a", pool_students[5], 1, "15:00", dur=60,
        topic="[QA Конфликт A] Слот 15:00 (занят)",
        notes="Перетащите Конфликт B на 15:00 для проверки 409 конфликта.",
    )
    _ensure_marker_lesson(
        "qa_target_conflict_b", main_student, 1, "16:30", dur=60,
        topic="[QA Конфликт B] Урок ученика 16:30",
        notes="При переносе на 15:00 должен сработать запрет наложения.",
    )
    # 3. Lesson for cancel & restore
    _ensure_marker_lesson(
        "qa_target_cancel_restore", main_student, 1, "11:00", dur=60,
        topic="[QA Тест отмены] Разбор задания №19",
        notes="Отмените с причиной, затем покажите отменённые в «Слоях» и восстановите.",
    )
    # 4. Erroneous lesson for allowed delete (cancelled first or ready for cancel->delete)
    delete_day = today + timedelta(days=3)
    if delete_day == free_day:
        delete_day += timedelta(days=1)
    _ensure_marker_lesson(
        "qa_target_delete_err", pool_students[6], 3, "11:00", dur=60, status="cancelled",
        topic="[QA Ошибочная запись — удалить] Дубль слота",
        notes="Отменённый слот для проверки кнопки «Удалить».",
        reason="Создан по ошибке (QA тест удаления)",
        exact_day=delete_day,
    )
    # 5. Vacation day (>= 2 lessons on `vacation_day`)
    if vacation_day == free_day:
        vacation_day += timedelta(days=7)
    _ensure_marker_lesson(
        "qa_target_vacation_1", main_student, 5, "11:00", dur=60,
        topic="[QA День исключения] Урок 1",
        notes="Добавьте исключение/отпуск на эту дату в Студии графика.",
        exact_day=vacation_day,
    )
    _ensure_marker_lesson(
        "qa_target_vacation_2", pool_students[7], 5, "17:30", dur=60,
        topic="[QA День исключения] Урок 2",
        notes="Второй урок в этот же день для предупреждения об отпуске.",
        exact_day=vacation_day,
    )
    # 6. Joint room lifecycle check + ready "soon" lesson placeholder
    _ensure_marker_lesson(
        "qa_target_room_joint", main_student, 1, "13:30", dur=60,
        topic="[QA Комната урока] Совместный разбор №24 и №26",
        notes="Войдите одновременно преподавателем и учеником через /lesson/<id>/room.",
        with_context=True,
    )
    # 7. Student-visible cancelled lesson (so student schedule hides cancelled by default!)
    _ensure_marker_lesson(
        "qa_target_student_cancelled_hidden", main_student, -2, "12:00", dur=60, status="cancelled",
        topic="[QA Отменён преподавателем] Скрытый урок",
        notes="Не должен загромождать основную сетку ученика по умолчанию.",
        reason="Отмена по согласованию (QA)",
    )

    db.session.flush()
    return {
        "trajectory_id": traj.course_id,
        "series_ids": series_ids,
        "free_day": free_day.isoformat(),
        "vacation_day": vacation_day.isoformat(),
        "target_lessons": adhoc_created_ids,
    }


def _seed_assignments_and_gradebook(
    teacher: User,
    main_student: Student,
    pool_students: list[Student],
    curr: dict[str, Any],
    now: datetime,
) -> dict[str, int]:
    """Seed homeworks across all 7 lifecycle states + Teacher review queue + Gradebook."""
    course = curr["course"]
    tasks = curr["tasks"]
    counts = {"assignments": 0, "submissions_pending_review": 0, "submissions_graded": 0}

    def _ensure_assignment(
        title: str,
        atype: str,
        deadline: datetime,
        task_nums: list[int],
        *,
        target_student: Student,
        sub_status: str,
        hide_before_start: bool = True,
        started_delta_h: int | None = None,
        submitted_delta_h: int | None = None,
        graded_delta_h: int | None = None,
        teacher_feedback: str | None = None,
        answers_spec: dict[int, dict[str, Any]] | None = None,
    ) -> Submission:
        a = Assignment.query.filter_by(created_by_id=teacher.id, title=title).first()
        if not a:
            a = Assignment(
                title=title,
                description=f"Учебная работа ({atype}) для комплексной проверки платформы.",
                assignment_type=atype,
                deadline=deadline,
                hard_deadline=False,
                hide_before_start=hide_before_start,
                allow_separate_submission=True,
                max_attempts_default=3,
                created_by_id=teacher.id,
                exam_course_id=course.id,
                is_active=True,
            )
            db.session.add(a)
            db.session.flush()
            for idx, tnum in enumerate(task_nums):
                t = curr["alloc_task"](target_student.student_id, tnum)
                db.session.add(
                    AssignmentTask(
                        assignment_id=a.assignment_id,
                        task_id=t.task_id,
                        order_index=idx,
                        max_score=t.max_score or 1,
                        requires_manual_grading=(tnum >= 24),
                    )
                )
            db.session.flush()
        counts["assignments"] += 1

        sub = Submission.query.filter_by(assignment_id=a.assignment_id, student_id=target_student.student_id).first()
        if not sub:
            total_max = sum(at.max_score for at in a.tasks)
            started_at = (now - timedelta(hours=started_delta_h)) if started_delta_h else None
            submitted_at = (now - timedelta(hours=submitted_delta_h)) if submitted_delta_h else None
            graded_at = (now - timedelta(hours=graded_delta_h)) if graded_delta_h else None

            total_score = 0
            sub = Submission(
                assignment_id=a.assignment_id,
                student_id=target_student.student_id,
                status=sub_status,
                assigned_at=now - timedelta(days=max(1, (started_delta_h or 24) // 24 + 1)),
                started_at=started_at,
                submitted_at=submitted_at,
                graded_at=graded_at,
                is_late=bool(deadline < (submitted_at or now) and sub_status in ("SUBMITTED", "GRADED")),
                max_score=total_max,
                teacher_feedback=teacher_feedback,
                results_published_at=graded_at,
            )
            db.session.add(sub)
            db.session.flush()

            if answers_spec:
                for at in a.tasks:
                    t_num = at.task.task_number
                    spec = answers_spec.get(t_num)
                    if not spec:
                        continue
                    sc = spec.get("score")
                    if isinstance(sc, int):
                        sc = max(0, min(sc, int(at.max_score or 1)))
                        total_score += sc
                    ans = Answer(
                        submission_id=sub.submission_id,
                        assignment_task_id=at.assignment_task_id,
                        value=spec.get("value"),
                        is_correct=spec.get("is_correct"),
                        score=sc,
                        max_score=at.max_score,
                        teacher_comment=spec.get("comment"),
                        needs_revision=bool(spec.get("needs_revision", False)),
                        reviewed_at=graded_at if sc is not None else None,
                        attempts_used=1,
                        student_code=spec.get("code"),
                        student_code_saved_at=submitted_at or started_at,
                    )
                    db.session.add(ans)
            if sub_status == "GRADED":
                sub.total_score = total_score
                sub.percentage = round((total_score / max(1, total_max)) * 100.0, 1)
                if not GradebookEntry.query.filter_by(submission_id=sub.submission_id).first():
                    db.session.add(
                        GradebookEntry(
                            student_id=target_student.student_id,
                            kind="assignment",
                            category=atype,
                            title=title,
                            comment=teacher_feedback,
                            score=total_score,
                            max_score=total_max,
                            submission_id=sub.submission_id,
                            created_by_user_id=teacher.id,
                        )
                    )
                counts["submissions_graded"] += 1
            elif sub_status in ("SUBMITTED", "NEEDS_MANUAL_REVIEW"):
                counts["submissions_pending_review"] += 1
            db.session.flush()
        return sub

    # 1) New (ASSIGNED, future deadline)
    _ensure_assignment(
        "[Новое ДЗ] Логика и таблицы истинности №2, №15",
        "homework",
        now + timedelta(days=4),
        [2, 8, 15],
        target_student=main_student,
        sub_status="ASSIGNED",
        hide_before_start=True,
    )
    # 2) In Progress (draft saved)
    _ensure_assignment(
        "[В работе] Рекурсия №16 и игра №19",
        "homework",
        now + timedelta(days=2),
        [16, 19],
        target_student=main_student,
        sub_status="IN_PROGRESS",
        hide_before_start=False,
        started_delta_h=3,
        answers_spec={16: {"value": "1024", "is_correct": None, "code": "from functools import lru_cache\nprint(1024)"}},
    )
    # 3) Approaching deadline (< 10h)
    _ensure_assignment(
        "[Срочный дедлайн] Обработка файлов №17 и строк №24",
        "homework",
        now + timedelta(hours=9),
        [17, 24],
        target_student=main_student,
        sub_status="IN_PROGRESS",
        hide_before_start=False,
        started_delta_h=1,
    )
    # 4) Overdue (past deadline)
    _ensure_assignment(
        "[Просрочено] Повторение комбинаторики №8",
        "homework",
        now - timedelta(days=2),
        [8, 15],
        target_student=main_student,
        sub_status="ASSIGNED",
        hide_before_start=False,
    )
    # 5) Submitted & awaiting manual Teacher review (Python code + answer)
    _ensure_assignment(
        "[На проверке] Сортировка и кластеры №26–27",
        "homework",
        now + timedelta(days=1),
        [24, 26],
        target_student=main_student,
        sub_status="NEEDS_MANUAL_REVIEW",
        started_delta_h=6,
        submitted_delta_h=2,
        answers_spec={
            24: {"value": "18", "is_correct": True, "code": "s = 'ABCAAB'\nprint(18)"},
            26: {"value": "312", "is_correct": None, "code": "data = sorted([10, 20, 30])\nprint(312)"},
        },
    )
    # 6) Checked / Graded historical homeworks & mock exam with feedback + revision item
    _ensure_assignment(
        "[Проверено] Базовый модуль: №2, №8, №16",
        "homework",
        now - timedelta(days=21),
        [2, 8, 16],
        target_student=main_student,
        sub_status="GRADED",
        started_delta_h=520,
        submitted_delta_h=516,
        graded_delta_h=504,
        teacher_feedback="Отличный старт! Формулы алгебры логики и базовая рекурсия освоены на 100%.",
        answers_spec={
            2: {"value": "12", "is_correct": True, "score": 1, "comment": "Верно!"},
            8: {"value": "256", "is_correct": True, "score": 1, "comment": "Чистое решение через itertools."},
            16: {"value": "1024", "is_correct": True, "score": 1, "comment": "Отлично применён lru_cache."},
        },
    )
    _ensure_assignment(
        "[Проверено с замечаниями] Пробная работа №17, №24, №27",
        "exam",
        now - timedelta(days=7),
        [17, 24, 27],
        target_student=main_student,
        sub_status="GRADED",
        started_delta_h=180,
        submitted_delta_h=175,
        graded_delta_h=168,
        teacher_feedback="Хорошая скорость, но в №27 потерян крайний индекс — вернул на доработку разбор границы.",
        answers_spec={
            17: {"value": "8450", "is_correct": True, "score": 1, "comment": "Безошибочно!"},
            24: {"value": "18", "is_correct": True, "score": 1, "comment": "Оптимально за O(N)."},
            27: {"value": "90100", "is_correct": False, "score": 1, "comment": "Проверь граничный сдвиг окна", "needs_revision": True},
        },
    )

    # Extra pool submissions pending review so Teacher review queue has several students
    for idx, ps in enumerate(pool_students[:4]):
        _ensure_assignment(
            f"[Пул ДЗ на проверку #{idx + 1}] Практика №17 и №24",
            "homework",
            now + timedelta(days=2),
            [17, 24],
            target_student=ps,
            sub_status="NEEDS_MANUAL_REVIEW" if idx < 2 else "GRADED",
            started_delta_h=12 + idx,
            submitted_delta_h=4 + idx,
            graded_delta_h=(2 if idx >= 2 else None),
            teacher_feedback=("Отличная работа!" if idx >= 2 else None),
            answers_spec={
                17: {"value": "8450", "is_correct": True, "score": 1 if idx >= 2 else None},
                24: {"value": "18" if idx != 3 else "17", "is_correct": (idx != 3), "score": (1 if idx == 2 else (0 if idx == 3 else None)), "code": "print(18)"},
            },
        )
    return counts


def _seed_analytics_gamification_and_modules(
    teacher: User,
    main_student: Student,
    pool_students: list[Student],
    curr: dict[str, Any],
    now: datetime,
    today: date,
) -> dict[str, Any]:
    """Seed analytics, mastery, theory and gamification data, then recalculate XP/Achievements."""
    nodes = curr["nodes"]
    tasks = curr["tasks"]
    theory_blocks = curr["theory_blocks"]

    # 1. Main student + cohort AnalyticsEvent history (trainer solves + graded checks) for charts & radar
    if main_student.user_id:
        existing_ev = AnalyticsEvent.query.filter_by(user_id=main_student.user_id).count()
        if existing_ev == 0:
            rating = 1000.0
            for idx, (num, is_ok, d_ago) in enumerate([
                (2, True, 45), (8, True, 42), (15, False, 38), (15, True, 35),
                (16, True, 28), (17, True, 21), (19, False, 16), (19, True, 12),
                (24, True, 8), (26, True, 5), (27, False, 3), (27, True, 1),
            ]):
                delta = 26.0 if is_ok else -14.0
                new_r = rating + delta
                t_obj = tasks[num]
                n_obj = nodes[num]
                db.session.add(
                    AnalyticsEvent(
                        user_id=main_student.user_id,
                        node_id=n_obj.id,
                        task_id=t_obj.task_id,
                        submission_id=None,
                        is_correct=is_ok,
                        task_difficulty=t_obj.difficulty_level,
                        old_rating=rating,
                        new_rating=new_r,
                        mmr_delta=delta,
                        task_type=num,
                        attempt_no=1,
                        mode="trainer",
                        time_spent_sec=95 + idx * 14,
                        timestamp=now - timedelta(days=d_ago),
                    )
                )
                rating = new_r
                um = UserMastery.query.filter_by(user_id=main_student.user_id, node_id=n_obj.id).first()
                if not um:
                    db.session.add(
                        UserMastery(
                            user_id=main_student.user_id,
                            node_id=n_obj.id,
                            rating=new_r,
                            volatility=220.0,
                            streak_days=3 if is_ok else 0,
                            last_practiced_at=now - timedelta(days=d_ago),
                            solved_count=1,
                            calibration_done=True,
                        )
                    )
                else:
                    um.rating = new_r
                    um.solved_count += 1
                    um.last_practiced_at = now - timedelta(days=d_ago)

                utm = UserTaskMMR.query.filter_by(user_id=main_student.user_id, task_type=num).first()
                if not utm:
                    db.session.add(UserTaskMMR(user_id=main_student.user_id, task_type=num, mmr=new_r, solved_count=1))
                else:
                    utm.mmr = new_r
                    utm.solved_count += 1

                sts = StudentTaskStatistics.query.filter_by(student_id=main_student.student_id, course_id=curr["course"].id, task_number=num).first()
                if not sts:
                    db.session.add(
                        StudentTaskStatistics(
                            student_id=main_student.student_id,
                            course_id=curr["course"].id,
                            task_number=num,
                            manual_correct=1 if is_ok else 0,
                            manual_incorrect=0 if is_ok else 1,
                        )
                    )

        # Give 2 pool students distinct positive vs struggling signals for Teacher Dashboard "Набирают темп" / "Нужна помощь"
        for idx, ps in enumerate(pool_students[:4]):
            if ps.user_id and AnalyticsEvent.query.filter_by(user_id=ps.user_id).count() == 0:
                good = idx < 2
                db.session.add(
                    AnalyticsEvent(
                        user_id=ps.user_id,
                        node_id=nodes[17].id,
                        task_id=tasks[17].task_id,
                        submission_id=None,
                        is_correct=good,
                        task_difficulty=2,
                        old_rating=1000.0,
                        new_rating=1045.0 if good else 940.0,
                        mmr_delta=45.0 if good else -60.0,
                        task_type=17,
                        attempt_no=1,
                        mode="trainer",
                        time_spent_sec=110,
                        timestamp=now - timedelta(days=2),
                    )
                )

    # 2. Theory State
    for idx, tb in enumerate(theory_blocks):
        if not StudentTheoryState.query.filter_by(student_id=main_student.student_id, course_id=curr["course"].id, task_number=tb.task_number).first():
            is_read = idx < 3
            db.session.add(
                StudentTheoryState(
                    student_id=main_student.student_id,
                    course_id=curr["course"].id,
                    task_number=tb.task_number,
                    is_bookmarked=(idx in (1, 3)),
                    is_read=is_read,
                    reading_progress=100 if is_read else 45,
                    last_opened_at=moscow_now() - timedelta(days=idx + 1),
                )
            )

    # 3. Streak + Achievements + XP (strictly via real platform services)
    set_student_streak(main_student, 12, frozen=False, commit=False)
    set_student_weekly_streak(main_student, 5, frozen=False, commit=False)
    main_student.last_activity_date = today
    main_student.study_time_seconds = max(main_student.study_time_seconds or 0, 14400)
    db.session.flush()
    process_achievement_event(main_student, "first_lesson", commit=False)
    process_achievement_event(main_student, "first_homework", commit=False)
    check_and_grant_dynamic_achievements(main_student, commit=False)
    xp_total = recalculate_student_xp(main_student, commit=False)

    db.session.flush()
    return {
        "xp": main_student.xp,
        "level": main_student.level,
        "streak_days": main_student.streak_days,
        "xp_recalculated": xp_total,
        "achievements_count": UserAchievement.query.filter_by(student_id=main_student.student_id).count(),
    }


def _seed_personal_timespace(
    teacher: User,
    student_user: User,
    today: date,
    now: datetime,
    target_lessons: dict[str, int],
) -> dict[str, Any]:
    """Seed TimeSpace Personal calendars, events, series, tasks, checklists, study sessions, reminders, notifications & trash."""

    def _ensure_cal(owner: User, name: str, color: str, sort_order: int, is_default: bool) -> PersonalCalendar:
        cal = PersonalCalendar.query.filter_by(owner_user_id=owner.id, name=name, deleted_at=None).first()
        if not cal:
            if is_default:
                existing_default = PersonalCalendar.query.filter_by(owner_user_id=owner.id, is_default=True, deleted_at=None).first()
                if existing_default:
                    existing_default.is_default = False
            cal = PersonalCalendar(
                owner_user_id=owner.id,
                name=name,
                color_token=color,
                sort_order=sort_order,
                is_visible=True,
                is_default=is_default,
                idempotency_key=_idemp(f"qa_cal_{owner.id}_{sort_order}_{name[:20]}"),
            )
            db.session.add(cal)
            db.session.flush()
        return cal

    def _ensure_event(
        owner: User,
        cal: PersonalCalendar,
        key: str,
        title: str,
        *,
        temporal_kind: str = "interval",
        day_off: int = 0,
        start_hhmm: str = "12:00",
        dur_min: int = 60,
        all_day_days: int = 1,
        color: str | None = None,
        blocks_avail: bool = False,
        deleted: bool = False,
        note: str = "",
    ) -> PersonalEvent:
        idem = _idemp(key)
        ev = PersonalEvent.query.filter_by(owner_user_id=owner.id, idempotency_key=idem).first()
        if ev:
            return ev
        d = today + timedelta(days=day_off)
        kwargs: dict[str, Any] = {
            "owner_user_id": owner.id,
            "calendar_id": cal.id,
            "title": title,
            "description": note,
            "temporal_kind": temporal_kind,
            "timezone_name": DEFAULT_TZ,
            "status": "planned",
            "color_token": color or cal.color_token,
            "blocks_availability": blocks_avail,
            "idempotency_key": idem,
            "deleted_at": (now - timedelta(hours=3)) if deleted else None,
        }
        if temporal_kind == "all_day":
            kwargs["starts_on"] = d
            kwargs["ends_on"] = d + timedelta(days=max(1, all_day_days))
        else:
            s_utc = _dt_msk(d, start_hhmm)
            kwargs["starts_at"] = s_utc
            kwargs["ends_at"] = s_utc + timedelta(minutes=dur_min) if temporal_kind == "interval" else None
        ev = PersonalEvent(**kwargs)
        db.session.add(ev)
        db.session.flush()
        return ev

    def _ensure_task(
        owner: User,
        cal: PersonalCalendar,
        key: str,
        title: str,
        *,
        planned_off: int | None = None,
        status: str = "active",
        priority: str = "normal",
        checklist: list[dict[str, Any]] | None = None,
        schedule_hhmm: str | None = None,
        schedule_dur: int = 60,
        deleted: bool = False,
    ) -> PersonalTask:
        idem = _idemp(key)
        task = PersonalTask.query.filter_by(owner_user_id=owner.id, idempotency_key=idem).first()
        if task:
            return task
        p_date = (today + timedelta(days=planned_off)) if planned_off is not None else None
        task = PersonalTask(
            owner_user_id=owner.id,
            calendar_id=cal.id,
            title=title,
            description="Задача QA для проверки планирования и чек-листов.",
            checklist=checklist or [],
            status=status,
            priority=priority,
            planned_on=p_date,
            deadline_at=_dt_msk(p_date, "21:00") if p_date else None,
            timezone_name=DEFAULT_TZ,
            completed_at=(now - timedelta(days=1)) if status == "completed" else None,
            idempotency_key=idem,
            deleted_at=(now - timedelta(hours=2)) if deleted else None,
        )
        db.session.add(task)
        db.session.flush()
        if schedule_hhmm and p_date and not deleted:
            s_utc = _dt_msk(p_date, schedule_hhmm)
            b_idem = _idemp(f"{key}_blk")
            if not PlannedTaskBlock.query.filter_by(owner_user_id=owner.id, idempotency_key=b_idem).first():
                db.session.add(
                    PlannedTaskBlock(
                        owner_user_id=owner.id,
                        task_id=task.id,
                        starts_at=s_utc,
                        ends_at=s_utc + timedelta(minutes=schedule_dur),
                        timezone_name=DEFAULT_TZ,
                        status="planned" if status != "completed" else "completed",
                        idempotency_key=b_idem,
                    )
                )
        return task

    # Ensure reminder preferences enabled cleanly
    for u in (teacher, student_user):
        if not TimeSpaceReminderPreference.query.filter_by(owner_user_id=u.id).first():
            db.session.add(TimeSpaceReminderPreference(owner_user_id=u.id, in_app_enabled=True, quiet_hours_enabled=False, timezone_name=DEFAULT_TZ))

    # --- Teacher Personal TimeSpace ---
    t_cal_1 = _ensure_cal(teacher, "Методика и проверка", "blue", 1, True)
    t_cal_2 = _ensure_cal(teacher, "Личные дела", "emerald", 2, False)
    t_cal_3 = _ensure_cal(teacher, "Подготовка к вебинарам", "violet", 3, False)

    t_ev_prep = _ensure_event(teacher, t_cal_1, "qa_t_ev_prep_today", "[QA] Проверка пула ДЗ по №26", day_off=0, start_hhmm="13:15", dur_min=45, blocks_avail=True)
    _ensure_event(teacher, t_cal_2, "qa_t_ev_edit_del", "[QA Личное — редактировать/удалить] Обед и отдых", day_off=2, start_hhmm="13:15", dur_min=45)
    _ensure_event(teacher, t_cal_3, "qa_t_ev_allday", "[QA Весь день] Методический день кафедры", temporal_kind="all_day", day_off=4)
    _ensure_event(teacher, t_cal_2, "qa_t_ev_trash", "[QA Корзина преподавателя] Старый созвон", day_off=1, start_hhmm="08:30", dur_min=30, deleted=True)

    _ensure_task(teacher, t_cal_1, "qa_t_task_inbox_1", "[Inbox] Обновить подборку задач №27", priority="high")
    _ensure_task(teacher, t_cal_1, "qa_t_task_planned_1", "Проверить код Артёма Соколова", planned_off=1, schedule_hhmm="13:15", schedule_dur=45, checklist=[
        {"id": "t1", "text": "Проверить №24", "done": True},
        {"id": "t2", "text": "Оставить комментарий по №26", "done": False},
    ])
    _ensure_task(teacher, t_cal_2, "qa_t_task_done_1", "Подготовить пробник мая", planned_off=-2, status="completed")

    # --- Student Personal TimeSpace ---
    s_cal_study = _ensure_cal(student_user, "Учёба и ЕГЭ", "blue", 1, True)
    s_cal_personal = _ensure_cal(student_user, "Личное время", "emerald", 2, False)
    s_cal_sport = _ensure_cal(student_user, "Спорт и отдых", "amber", 3, False)
    s_cal_olymp = _ensure_cal(student_user, "Олимпиады", "violet", 4, False)

    s_ev_main = _ensure_event(student_user, s_cal_personal, "qa_s_ev_edit_del", "[QA Личное — редактировать/удалить] Поход в библиотеку", day_off=2, start_hhmm="15:30", dur_min=60)
    _ensure_event(student_user, s_cal_study, "qa_s_ev_allday", "[QA Весь день] Школьный пробник по информатике", temporal_kind="all_day", day_off=3)
    # Overlapping personal events (for collision column check)
    _ensure_event(student_user, s_cal_sport, "qa_s_ev_overlap_1", "Тренировка в зале (пересечение 1)", day_off=2, start_hhmm="17:00", dur_min=90)
    _ensure_event(student_user, s_cal_olymp, "qa_s_ev_overlap_2", "Разбор олимпиадной задачи (пересечение 2)", day_off=2, start_hhmm="17:30", dur_min=90)
    # Trashed items (for Restore from Trash)
    _ensure_event(student_user, s_cal_personal, "qa_s_ev_trash", "[QA Корзина] Отменённая встреча клуба", day_off=1, start_hhmm="09:00", dur_min=45, deleted=True)
    _ensure_task(student_user, s_cal_study, "qa_s_task_trash", "[QA Корзина дело] Старая заметка", planned_off=1, deleted=True)

    # Repeating Personal Event Series (2 series for Student)
    for ser_key, s_title, cal_obj, r_days, hhmm, dur in [
        ("qa_s_series_1", "Повтор конспектов (пн/ср/пт)", s_cal_study, [0, 2, 4], "08:30", 30),
        ("qa_s_series_2", "Тренировочный мини-тест (сб)", s_cal_olymp, [5], "15:00", 45),
    ]:
        ser_idem = _idemp(ser_key)
        if not PersonalEventSeries.query.filter_by(owner_user_id=student_user.id, idempotency_key=ser_idem).first():
            db.session.add(
                PersonalEventSeries(
                    owner_user_id=student_user.id,
                    calendar_id=cal_obj.id,
                    title=s_title,
                    timezone_name=DEFAULT_TZ,
                    starts_on=today - timedelta(days=7),
                    starts_local_time=dt_time(int(hhmm[:2]), int(hhmm[3:])),
                    occurrence_key_time=dt_time(int(hhmm[:2]), int(hhmm[3:])),
                    duration_minutes=dur,
                    recurrence={"freq": "weekly", "by_weekday": r_days, "interval": 1},
                    color_token=cal_obj.color_token,
                    idempotency_key=ser_idem,
                )
            )

    # Student Tasks: undated, scheduled, completed, multi-item checklist
    _ensure_task(student_user, s_cal_study, "qa_s_task_inbox_1", "[Без даты] Повторить формулы Хартли и комбинаторику", priority="high", checklist=[
        {"id": "i1", "text": "Выписать степени двойки до 2^16", "done": True},
        {"id": "i2", "text": "Решить 5 задач №7 на звук и изображения", "done": False},
        {"id": "i3", "text": "Проверить перевод единиц (биты/байты)", "done": False},
    ])
    _ensure_task(student_user, s_cal_study, "qa_s_task_inbox_2", "[Без даты — перетащить на сетку] Написать код №24")
    _ensure_task(student_user, s_cal_study, "qa_s_task_sched_1", "Решить подборку №17 на файлы", planned_off=1, schedule_hhmm="18:00", schedule_dur=45, checklist=[
        {"id": "s1", "text": "Скачать файл 17.txt", "done": True},
        {"id": "s2", "text": "Сдать ответ преподавателю", "done": False},
    ])
    _ensure_task(student_user, s_cal_personal, "qa_s_task_done_1", "Собрать конспекты за апрель", planned_off=-1, status="completed")

    # Student StudySessions
    for key, s_title, off, hhmm, dur, st in [
        ("qa_s_study_past", "Самоподготовка: №16 рекурсия", -3, "17:00", 50, "completed"),
        ("qa_s_study_up", "Самоподготовка: №26 жадный алгоритм", 3, "17:00", 60, "planned"),
    ]:
        idem = _idemp(key)
        if not StudySession.query.filter_by(owner_user_id=student_user.id, idempotency_key=idem).first():
            s_utc = _dt_msk(today + timedelta(days=off), hhmm)
            db.session.add(
                StudySession(
                    owner_user_id=student_user.id,
                    calendar_id=s_cal_study.id,
                    title=s_title,
                    goal="Отработать скорость реализации на Python",
                    starts_at=s_utc,
                    ends_at=s_utc + timedelta(minutes=dur),
                    timezone_name=DEFAULT_TZ,
                    status=st,
                    completed_at=s_utc + timedelta(minutes=dur) if st == "completed" else None,
                    idempotency_key=idem,
                )
            )

    # Reminders (Student & Teacher) + Notifications (Read & Unread)
    room_lesson_id = target_lessons.get("qa_target_room_joint")
    rem_specs = [
        (teacher, "qa_t_rem_standalone", "standalone", None, "Проверить сдачи учеников (QA)", "absolute", None, now + timedelta(hours=3)),
        (teacher, "qa_t_rem_event", "personal_event", t_ev_prep.id, "Начало проверки ДЗ", "relative", -600, None),
        (student_user, "qa_s_rem_standalone", "standalone", None, "Загрузить решение №27 до вечера", "absolute", None, now + timedelta(hours=4)),
        (student_user, "qa_s_rem_event", "personal_event", s_ev_main.id, "Собрать тетрадь перед выходом", "relative", -900, None),
    ]
    if room_lesson_id:
        rem_specs.append((student_user, "qa_s_rem_lesson", "lesson", room_lesson_id, "Подготовка к совместному уроку", "relative", -900, None))
        rem_specs.append((teacher, "qa_t_rem_lesson", "lesson", room_lesson_id, "Открыть доску перед уроком", "relative", -900, None))

    for owner, rkey, ttype, tid, rtitle, rkind, offset_s, abs_dt in rem_specs:
        idem = _idemp(rkey)
        if not ReminderSchedule.query.filter_by(owner_user_id=owner.id, idempotency_key=idem).first():
            sid = str(uuid.uuid4())
            sched = ReminderSchedule(
                schedule_id=sid,
                owner_user_id=owner.id,
                target_type=ttype,
                target_id=tid,
                title=rtitle,
                note="Автоматическое напоминание QA",
                rule_kind=rkind,
                relative_anchor="start" if rkind == "relative" else None,
                offset_seconds=offset_s,
                absolute_at=abs_dt,
                timezone_name=DEFAULT_TZ,
                is_active=True,
                idempotency_key=idem,
            )
            db.session.add(sched)
            db.session.flush()
            enqueue_outbox(event_type="schedule_created", target_type=ttype, target_id=tid, owner_user_id=owner.id, schedule_id=sid)

    # Read & Unread In-App Notifications
    for u, n_items in [
        (teacher, [
            ("timespace_reminder", "Напоминание: Проверка пула ДЗ по №26", "Артём Соколов отправил решение №26 на проверку.", "/assignments", False),
            ("lesson_scheduled", "Подтверждена серия регулярных уроков", "Слоты расписания готовы к ручному тестированию.", "/schedule", True),
        ]),
        (student_user, [
            ("timespace_reminder", "Скоро урок: Совместный разбор №24 и №26", "Не забудьте открыть тетрадь и проверить домашнее задание.", "/schedule", False),
            ("homework_checked", "Проверено ДЗ: Пробная работа №17, №24, №27", "Преподаватель оставил комментарий по №27.", "/assignments", False),
            ("achievement_unlocked", "Получена награда: Первый урок и серия активности", "Вы продолжаете серию 12 дней подряд!", "/dashboard", True),
        ]),
    ]:
        for kind, ntitle, nbody, nlink, is_read in n_items:
            if not UserNotification.query.filter_by(user_id=u.id, title=ntitle).first():
                db.session.add(
                    UserNotification(
                        user_id=u.id,
                        kind=kind,
                        title=ntitle,
                        body=nbody,
                        link_url=nlink,
                        is_read=is_read,
                        telegram_sent=False,
                    )
                )

    db.session.flush()
    process_reminders(now=now, limit=50)
    return {
        "teacher_calendars": PersonalCalendar.query.filter_by(owner_user_id=teacher.id, deleted_at=None).count(),
        "student_calendars": PersonalCalendar.query.filter_by(owner_user_id=student_user.id, deleted_at=None).count(),
    }


def seed_qa_acceptance(
    *,
    target_env: str,
    credentials: QACredentials,
    is_qa_pool: bool = True,
) -> dict[str, Any]:
    """Idempotently create and populate the QA Teacher, Primary Student, and synthetic pool."""
    assert_qa_namespace_is_safe()
    today = _today_msk()
    now = utc_now()

    teacher = _get_or_create_user(
        credentials.teacher_username,
        f"qa.accept.teacher@{SYNTHETIC_DOMAIN}",
        "tutor",
        "Елена Волкова",
        DEFAULT_TZ,
        credentials.teacher_password,
        is_qa_pool=is_qa_pool,
    )
    student_user = _get_or_create_user(
        credentials.student_username,
        f"qa.accept.student@{SYNTHETIC_DOMAIN}",
        "student",
        "Артём Соколов",
        DEFAULT_TZ,
        credentials.student_password,
        is_qa_pool=is_qa_pool,
    )

    main_student = Student.query.filter_by(user_id=student_user.id).first()
    if not main_student:
        main_student = Student(
            user_id=student_user.id,
            mentor_id=teacher.id,
            name="Артём Соколов (QA)",
            email=f"qa.accept.student@{SYNTHETIC_DOMAIN}",
            lessons_balance=24,
            target_score=92,
            diagnostic_level="Средний+ (76)",
            strengths="Алгебра логики (№2, №15), рекурсия №16, код на Python",
            weaknesses="Динамическое программирование №27, сложная комбинаторика №8",
            category="ЕГЭ",
            goal_text="Выйти на 90+ баллов по информатике",
            programming_language="Python",
            school_class=11,
            is_active=True,
        )
        db.session.add(main_student)
        db.session.flush()
    else:
        main_student.lessons_balance = max(int(main_student.lessons_balance or 0), 20)
        main_student.is_active = True
    _link_teacher_student(teacher, student_user, main_student, "Информатика")

    pool_students: list[Student] = []
    for row in POOL_ROSTER:
        uname = f"{POOL_PREFIX}{row['slug']}"
        u = _get_or_create_user(
            uname,
            f"qa.pool.{row['slug']}@{SYNTHETIC_DOMAIN}",
            "student",
            row["name"],
            row["tz"],
            credentials.pool_password,
            is_qa_pool=is_qa_pool,
        )
        st = Student.query.filter_by(user_id=u.id).first()
        if not st:
            st = Student(
                user_id=u.id,
                mentor_id=teacher.id,
                name=row["name"],
                email=f"qa.pool.{row['slug']}@{SYNTHETIC_DOMAIN}",
                lessons_balance=10,
                target_score=row["score"],
                category=row["cat"],
                school_class=row["cls"],
                programming_language="Python",
                is_active=True,
            )
            db.session.add(st)
            db.session.flush()
        _link_teacher_student(teacher, u, st, row["subject"])
        pool_students.append(st)

    curr = _ensure_curriculum(teacher)

    grp = SchoolGroup.query.filter_by(owner_user_id=teacher.id, title="ЕГЭ Информатика 2026 (QA)").first()
    if not grp:
        grp = SchoolGroup(
            title="ЕГЭ Информатика 2026 (QA)",
            subject="Информатика",
            description="Учебная группа приёмки для аналитики преподавателя и массовых действий.",
            status="active",
            owner_user_id=teacher.id,
            course_id=curr["course"].id,
            tag="Мини-группа QA",
        )
        db.session.add(grp)
        db.session.flush()
    for st_member in [main_student, *pool_students[:5]]:
        if not GroupStudent.query.filter_by(group_id=grp.group_id, student_id=st_member.student_id).first():
            db.session.add(GroupStudent(group_id=grp.group_id, student_id=st_member.student_id, added_by_user_id=teacher.id))

    avail_info = _seed_availability_and_exceptions(teacher, today)
    sched_info = _seed_lessons_and_series(teacher, main_student, pool_students, curr, today)
    hw_info = _seed_assignments_and_gradebook(teacher, main_student, pool_students, curr, now)
    gam_info = _seed_analytics_gamification_and_modules(teacher, main_student, pool_students, curr, now, today)
    ts_info = _seed_personal_timespace(teacher, student_user, today, now, sched_info["target_lessons"])

    db.session.commit()
    return {
        "environment": target_env,
        "teacher": {"user_id": teacher.id, "username": teacher.username, "tz": teacher.timezone_iana},
        "student": {"user_id": student_user.id, "student_id": main_student.student_id, "username": student_user.username, "lessons_balance": main_student.lessons_balance},
        "pool_students_count": len(pool_students),
        "schedule": sched_info,
        "availability": avail_info,
        "homeworks": hw_info,
        "gamification": gam_info,
        "timespace": ts_info,
    }


def ensure_soon_lesson(*, in_minutes: int = 10, duration: int = 60) -> dict[str, Any]:
    """Create or reschedule a near-term planned lesson so two testers can immediately test live room + reminders."""
    assert_qa_namespace_is_safe()
    teacher = User.query.filter_by(username=TEACHER_USERNAME).first()
    student_user = User.query.filter_by(username=STUDENT_USERNAME).first()
    if not teacher or not student_user or not student_user.student_profile:
        raise RuntimeError("QA acceptance accounts are not initialized yet. Run 'init' first.")

    main_student = student_user.student_profile
    now = utc_now()
    start_at = (now + timedelta(minutes=max(1, int(in_minutes)))).replace(second=0, microsecond=0)
    marker = "qa_target_soon_room_live"
    lesson = Lesson.query.filter_by(recurrence_key=marker).first()
    if not lesson:
        lesson = Lesson(
            student_id=main_student.student_id,
            teacher_id=teacher.id,
            subject="Информатика",
            lesson_type="regular",
            lesson_date=start_at,
            duration=duration,
            status="planned",
            topic="[QA Скоро начало] Совместный вход в интерактивную комнату",
            lesson_format="Теория + Практика",
            notes="Ближайший урок для совместной проверки комнаты, статуса и напоминаний.",
            content="### План ближайшего урока\n1. Подключение обоих участников в /lesson/<id>/room\n2. Проверка доски и заданий\n3. Завершение и списание баланса",
            recurrence_key=marker,
        )
        db.session.add(lesson)
        db.session.flush()
    else:
        lesson.lesson_date = start_at
        lesson.duration = duration
        lesson.status = "planned"

    # Also ensure an imminent 1-minute ReminderSchedule exists for student & teacher if needed
    db.session.commit()
    return {
        "lesson_id": lesson.lesson_id,
        "starts_at_utc": start_at.isoformat(),
        "starts_at_msk": start_at.astimezone(ZoneInfo(DEFAULT_TZ)).strftime("%Y-%m-%d %H:%M"),
        "room_url": f"/lesson/{lesson.lesson_id}/room",
    }


def refresh_qa_dates() -> dict[str, Any]:
    """Extend recurring future horizon and refresh relative named test slots without touching existing user work."""
    assert_qa_namespace_is_safe()
    teacher = User.query.filter_by(username=TEACHER_USERNAME).first()
    student_user = User.query.filter_by(username=STUDENT_USERNAME).first()
    if not teacher or not student_user or not student_user.student_profile:
        raise RuntimeError("QA acceptance accounts are not initialized yet. Run 'init' first.")

    today = _today_msk()
    now = utc_now()
    main_student = student_user.student_profile
    pool_students = (
        Student.query.join(User, Student.user_id == User.id)
        .filter(User.username.in_(POOL_USERNAMES))
        .order_by(User.username.asc())
        .all()
    )
    curr = _ensure_curriculum(teacher)

    grp = SchoolGroup.query.filter_by(owner_user_id=teacher.id, title="ЕГЭ Информатика 2026 (QA)").first()
    if not grp:
        grp = SchoolGroup(
            title="ЕГЭ Информатика 2026 (QA)",
            subject="Информатика",
            description="Учебная группа приёмки для аналитики преподавателя и массовых действий.",
            status="active",
            owner_user_id=teacher.id,
            course_id=curr["course"].id,
            tag="Мини-группа QA",
        )
        db.session.add(grp)
        db.session.flush()
    for st_member in [main_student, *pool_students[:5]]:
        if not GroupStudent.query.filter_by(group_id=grp.group_id, student_id=st_member.student_id).first():
            db.session.add(GroupStudent(group_id=grp.group_id, student_id=st_member.student_id, added_by_user_id=teacher.id))

    avail_info = _seed_availability_and_exceptions(teacher, today)
    sched_info = _seed_lessons_and_series(teacher, main_student, pool_students, curr, today)
    ts_info = _seed_personal_timespace(teacher, student_user, today, now, sched_info["target_lessons"])
    db.session.commit()
    return {"refreshed_at": now.isoformat(), "schedule": sched_info, "availability": avail_info, "timespace": ts_info}


def reset_qa_acceptance(*, target_env: str, credentials: QACredentials, is_qa_pool: bool = True) -> dict[str, Any]:
    """Surgically purge only deterministic QA acceptance accounts and re-seed fresh from relative now."""
    assert_qa_namespace_is_safe()
    qa_users = User.query.filter(
        User.username.in_([TEACHER_USERNAME, STUDENT_USERNAME, *POOL_USERNAMES])
    ).all()
    qa_user_ids = [u.id for u in qa_users]
    if qa_user_ids:
        qa_student_ids = [s.student_id for s in Student.query.filter(Student.user_id.in_(qa_user_ids)).all()]
        # Clean dependent rows in safe foreign-key order
        ReminderDelivery.query.filter(ReminderDelivery.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        ReminderOutbox.query.filter(ReminderOutbox.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        ReminderSchedule.query.filter(ReminderSchedule.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        TimeSpaceReminderPreference.query.filter(TimeSpaceReminderPreference.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        StudySession.query.filter(StudySession.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        PlannedTaskBlock.query.filter(PlannedTaskBlock.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        PersonalTask.query.filter(PersonalTask.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        PersonalEvent.query.filter(PersonalEvent.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        PersonalEventSeries.query.filter(PersonalEventSeries.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        PersonalCalendar.query.filter(PersonalCalendar.owner_user_id.in_(qa_user_ids)).delete(synchronize_session=False)

        if qa_student_ids:
            GradebookEntry.query.filter(GradebookEntry.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            for sub in Submission.query.filter(Submission.student_id.in_(qa_student_ids)).all():
                db.session.delete(sub)
            StudentLearningPlanItem.query.filter(StudentLearningPlanItem.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            StudentDiagnosticCheckpoint.query.filter(StudentDiagnosticCheckpoint.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            StudentTheoryState.query.filter(StudentTheoryState.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            StudentCourseEnrollment.query.filter(StudentCourseEnrollment.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            StudentTaskStatistics.query.filter(StudentTaskStatistics.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            StudentTaskSeen.query.filter(StudentTaskSeen.student_id.in_(qa_student_ids)).delete(synchronize_session=False)
            UserAchievement.query.filter(UserAchievement.student_id.in_(qa_student_ids)).delete(synchronize_session=False)

        for a in Assignment.query.filter(Assignment.created_by_id.in_(qa_user_ids)).all():
            db.session.delete(a)
        db.session.flush()
        for l_row in Lesson.query.filter(or_(Lesson.teacher_id.in_(qa_user_ids), Lesson.student_id.in_(qa_student_ids or [-1]))).all():
            db.session.delete(l_row)
        db.session.flush()
        for slot in RecurringLessonSlot.query.filter(RecurringLessonSlot.owner_user_id.in_(qa_user_ids)).all():
            db.session.delete(slot)
        for tr in LearningTrajectory.query.filter(or_(LearningTrajectory.created_by_user_id.in_(qa_user_ids), LearningTrajectory.student_id.in_(qa_student_ids or [-1]))).all():
            db.session.delete(tr)
        for grp in SchoolGroup.query.filter(SchoolGroup.owner_user_id.in_(qa_user_ids)).all():
            db.session.delete(grp)
        db.session.flush()
        TeacherWeeklyAvailability.query.filter(TeacherWeeklyAvailability.teacher_id.in_(qa_user_ids)).delete(synchronize_session=False)
        TeacherScheduleException.query.filter(TeacherScheduleException.teacher_id.in_(qa_user_ids)).delete(synchronize_session=False)
        TeacherStudent.query.filter(or_(TeacherStudent.teacher_id.in_(qa_user_ids), TeacherStudent.student_id.in_(qa_user_ids))).delete(synchronize_session=False)
        Enrollment.query.filter(or_(Enrollment.tutor_id.in_(qa_user_ids), Enrollment.student_id.in_(qa_user_ids))).delete(synchronize_session=False)
        AnalyticsEvent.query.filter(AnalyticsEvent.user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        UserMastery.query.filter(UserMastery.user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        UserTaskMMR.query.filter(UserTaskMMR.user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        UserNotification.query.filter(UserNotification.user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        UserConsent.query.filter(UserConsent.user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        AuditLog.query.filter(AuditLog.user_id.in_(qa_user_ids)).update({"user_id": None}, synchronize_session=False)
        TheoryGroup.query.filter(TheoryGroup.created_by.in_(qa_user_ids)).update({"created_by": None}, synchronize_session=False)
        TheoryBlock.query.filter(TheoryBlock.author_id.in_(qa_user_ids)).update({"author_id": None}, synchronize_session=False)
        Tasks.query.filter(Tasks.created_by_id.in_(qa_user_ids)).update({"created_by_id": None}, synchronize_session=False)
        GradebookEntry.query.filter(GradebookEntry.created_by_user_id.in_(qa_user_ids)).update({"created_by_user_id": None}, synchronize_session=False)
        UserProfile.query.filter(UserProfile.user_id.in_(qa_user_ids)).delete(synchronize_session=False)
        for st in Student.query.filter(Student.user_id.in_(qa_user_ids)).all():
            db.session.delete(st)
        for u in qa_users:
            db.session.delete(u)
        db.session.commit()

    return seed_qa_acceptance(target_env=target_env, credentials=credentials, is_qa_pool=is_qa_pool)


def get_qa_acceptance_status() -> dict[str, Any]:
    """Inspect current QA acceptance profiles, counts, and schedule test objects."""
    teacher = User.query.filter_by(username=TEACHER_USERNAME).first()
    student_user = User.query.filter_by(username=STUDENT_USERNAME).first()
    if not teacher or not student_user:
        return {"initialized": False}

    main_student = Student.query.filter_by(user_id=student_user.id).first()
    now = utc_now()
    t_lessons = Lesson.query.filter_by(teacher_id=teacher.id).all()
    lesson_dts = [(l, to_utc_instant(l.lesson_date, assume_utc_if_naive=True)) for l in t_lessons]
    hist_cnt = sum(1 for _l, dt in lesson_dts if dt and dt < now)
    up_7d = sum(1 for _l, dt in lesson_dts if dt and now <= dt <= now + timedelta(days=7))
    up_later = sum(1 for _l, dt in lesson_dts if dt and dt > now + timedelta(days=7))

    targets: dict[str, Any] = {}
    for l, dt in lesson_dts:
        if l.recurrence_key and l.recurrence_key.startswith("qa_target_"):
            targets[l.recurrence_key] = {
                "lesson_id": l.lesson_id,
                "status": l.status,
                "topic": l.topic,
                "starts_msk": dt.astimezone(ZoneInfo(DEFAULT_TZ)).strftime("%Y-%m-%d %H:%M") if dt else None,
            }

    return {
        "initialized": True,
        "teacher": {"id": teacher.id, "username": teacher.username, "role": teacher.role, "is_qa_pool": teacher.is_qa_pool},
        "student": {
            "user_id": student_user.id,
            "student_id": main_student.student_id if main_student else None,
            "username": student_user.username,
            "lessons_balance": main_student.lessons_balance if main_student else None,
            "xp": main_student.xp if main_student else None,
            "level": main_student.level if main_student else None,
            "streak_days": main_student.streak_days if main_student else None,
        },
        "pool_count": User.query.filter(User.username.in_(POOL_USERNAMES)).count(),
        "teacher_lessons": {"total": len(t_lessons), "historical": hist_cnt, "next_7d": up_7d, "after_7d": up_later},
        "recurring_series": RecurringLessonSlot.query.filter_by(owner_user_id=teacher.id).count(),
        "submissions_total": Submission.query.filter_by(student_id=main_student.student_id).count() if main_student else 0,
        "schedule_targets": targets,
    }
