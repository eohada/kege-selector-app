"""
Seed demo dataset for manual QA.

Creates:
- 1 tutor
- 2 students (+ linked Student rows)
- 2 parents
- Family ties (parent -> student)
- Enrollments (student -> tutor)
- Several lessons per student (different lesson_type + status)
- (Optional) one group with both students

Passwords for all created users are set to: 123

Run:
  python scripts/seed_demo_data.py --sqlite
  # или на сервере: python scripts/seed_demo_data.py
"""

import os
import sys
import secrets
from datetime import timedelta
import argparse
from sqlalchemy import text

if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from werkzeug.security import generate_password_hash

from app import create_app, db
from core.db_models import (
    moscow_now,
    User, UserProfile,
    Student, Lesson,
    Enrollment, FamilyTie,
    SchoolGroup, GroupStudent,
)
from app.utils.db_migrations import ensure_schema_columns
from safety_gate import require_disposable_database


def _get_or_create_user(*, username: str, role: str, email: str | None = None, timezone: str | None = None) -> User:
    u = User.query.filter_by(username=username).first()
    if u:
        u.role = role
        u.is_active = True
        if email:
            u.email = email
        u.password_hash = generate_password_hash(secrets.token_urlsafe(48))
        u.must_change_password = True
        u.session_version = int(u.session_version or 0) + 1
    else:
        u = User(
            username=username,
            email=email,
            password_hash=generate_password_hash(secrets.token_urlsafe(48)),
            role=role,
            is_active=True,
            must_change_password=True,
            created_at=moscow_now(),
        )
        db.session.add(u)
        db.session.flush()

    if timezone:
        prof = UserProfile.query.filter_by(user_id=u.id).first()
        if not prof:
            prof = UserProfile(user_id=u.id, timezone=timezone)
            db.session.add(prof)
        else:
            prof.timezone = timezone
    return u


def _get_or_create_student_entity(*, name: str, email: str) -> Student:
    s = Student.query.filter_by(email=email).first()
    if s:
        s.name = name
        s.is_active = True
        return s
    s = Student(
        name=name,
        email=email,
        category="ЕГЭ",
        programming_language="Python",
        school_class=11,
        target_score=90,
        is_active=True,
        created_at=moscow_now(),
    )
    db.session.add(s)
    db.session.flush()
    if not s.platform_id:
        s.platform_id = f"DEMO-{s.student_id}"
    return s


def _ensure_family_tie(*, parent: User, student_user: User):
    tie = FamilyTie.query.filter_by(parent_id=parent.id, student_id=student_user.id).first()
    if not tie:
        tie = FamilyTie(
            parent_id=parent.id,
            student_id=student_user.id,
            access_level="full",
            is_confirmed=True,
            created_at=moscow_now(),
        )
        db.session.add(tie)
    else:
        tie.access_level = "full"
        tie.is_confirmed = True


def _ensure_enrollment(*, tutor: User, student_user: User, subject: str = "INFORMATICS_EGE_2026"):
    enr = Enrollment.query.filter_by(student_id=student_user.id, tutor_id=tutor.id, subject=subject).first()
    if not enr:
        enr = Enrollment(
            student_id=student_user.id,
            tutor_id=tutor.id,
            subject=subject,
            status="active",
            created_at=moscow_now(),
        )
        db.session.add(enr)
    else:
        enr.status = "active"


def _ensure_group(*, tutor: User, title: str, student_entities: list[Student]) -> SchoolGroup:
    g = SchoolGroup.query.filter_by(title=title, owner_user_id=tutor.id).first()
    if not g:
        g = SchoolGroup(
            title=title,
            subject="Информатика (ЕГЭ)",
            description="Демо-группа для QA",
            status="active",
            owner_user_id=tutor.id,
            created_at=moscow_now(),
        )
        db.session.add(g)
        db.session.flush()
    for s in student_entities:
        link = GroupStudent.query.filter_by(group_id=g.group_id, student_id=s.student_id).first()
        if not link:
            db.session.add(GroupStudent(group_id=g.group_id, student_id=s.student_id, added_by_user_id=tutor.id))
    return g


def _seed_lessons(*, student_entity: Student):
    now_naive = moscow_now().replace(tzinfo=None)

    def upsert_lesson(key: str, **kwargs):
        topic = kwargs.get("topic")
        dt = kwargs.get("lesson_date")
        existing = Lesson.query.filter_by(student_id=student_entity.student_id, topic=topic, lesson_date=dt).first()
        if existing:
            for k, v in kwargs.items():
                setattr(existing, k, v)
            return existing
        l = Lesson(student_id=student_entity.student_id, **kwargs)
        db.session.add(l)
        return l

    upsert_lesson(
        "completed_regular",
        lesson_type="regular",
        lesson_date=now_naive - timedelta(days=7),
        duration=60,
        status="completed",
        topic="Демо: Логика (таблицы истинности)",
        notes="Разобрали базовые операции, примеры из КЕГЭ.",
        content="### Теория\n- И/ИЛИ/НЕ\n- Импликация\n",
        homework="Решить 5 задач по теме.",
        homework_status="assigned_done",
        homework_result_percent=80,
        homework_result_notes="Хорошо, но внимательнее с приоритетами операций.",
    )

    upsert_lesson(
        "in_progress",
        lesson_type="regular",
        lesson_date=now_naive - timedelta(minutes=30),
        duration=60,
        status="in_progress",
        topic="Демо: Таблицы и сортировка",
        notes="Урок идет сейчас.",
        homework_status="assigned_not_done",
    )

    upsert_lesson(
        "planned_exam",
        lesson_type="exam",
        lesson_date=now_naive + timedelta(days=3),
        duration=90,
        status="planned",
        topic="Демо: Пробник (мини)",
        notes="Проверочная работа.",
        homework_status="not_assigned",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite", action="store_true", help="Use the dedicated boostudy_demo_test.sqlite file")
    parser.add_argument("--apply", action="store_true", help="Apply only to an allowlisted local test database")
    parser.add_argument("--confirm-target", help="Exact database identity from the dry run")
    args = parser.parse_args()

    if args.sqlite:
        repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
        sqlite_path = os.path.join(repo_root, 'data', 'boostudy_demo_test.sqlite')
        database_url = f"sqlite:///{sqlite_path}"
        os.environ['DATABASE_URL'] = database_url
    else:
        database_url = os.environ.get('DATABASE_URL') or os.environ.get('SQLALCHEMY_DATABASE_URI') or ''

    try:
        identity = require_disposable_database(
            database_url,
            script_name='seed_demo_data.py',
            apply=args.apply,
            confirm_target=args.confirm_target,
        )
    except (RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    if not args.apply:
        print(f'Dry run: would seed demo records in {identity}; no database query was made.')
        return 0

    app = create_app()
    actual_identity = require_disposable_database(
        app.config.get('SQLALCHEMY_DATABASE_URI', ''),
        script_name='seed_demo_data.py',
        apply=True,
        confirm_target=args.confirm_target,
    )
    if actual_identity != identity:
        parser.error('Configured database changed after validation; refusing to continue.')

    with app.app_context():
        try:
            try:
                db.session.execute(text("SELECT 1"))
            except Exception:
                raise RuntimeError(
                    "Database is not reachable. "
                    "From local machine use --sqlite or run this script on the server where DATABASE_URL is reachable."
                )

            db.create_all()
            try:
                ensure_schema_columns(app)
            except Exception:
                pass

            tutor = _get_or_create_user(
                username="demo_tutor",
                role="tutor",
                email="demo_tutor@example.com",
                timezone="Europe/Moscow",
            )

            stu1_user = _get_or_create_user(
                username="demo_student_1",
                role="student",
                email="demo_student_1@example.com",
                timezone="Europe/Moscow",
            )
            stu2_user = _get_or_create_user(
                username="demo_student_2",
                role="student",
                email="demo_student_2@example.com",
                timezone="Asia/Tomsk",
            )

            stu1 = _get_or_create_student_entity(name="Демо Ученик 1", email="demo_student_1@example.com")
            stu2 = _get_or_create_student_entity(name="Демо Ученик 2", email="demo_student_2@example.com")

            parent1 = _get_or_create_user(
                username="demo_parent_1",
                role="parent",
                email="demo_parent_1@example.com",
                timezone="Europe/Moscow",
            )
            parent2 = _get_or_create_user(
                username="demo_parent_2",
                role="parent",
                email="demo_parent_2@example.com",
                timezone="Europe/Moscow",
            )

            _ensure_family_tie(parent=parent1, student_user=stu1_user)
            _ensure_family_tie(parent=parent2, student_user=stu2_user)
            _ensure_enrollment(tutor=tutor, student_user=stu1_user)
            _ensure_enrollment(tutor=tutor, student_user=stu2_user)

            _seed_lessons(student_entity=stu1)
            _seed_lessons(student_entity=stu2)

            _ensure_group(tutor=tutor, title="DEMO · Информатика ЕГЭ", student_entities=[stu1, stu2])

            db.session.commit()

            from app.auth.routes import send_password_reset_link
            recovery_results = [send_password_reset_link(user) for user in (tutor, stu1_user, stu2_user, parent1, parent2)]

            print("=" * 72)
            print("✅ DEMO DATA SEEDED")
            print("=" * 72)
            print(f"Recovery links sent: {sum(bool(result) for result in recovery_results)}/{len(recovery_results)}")
            print("Users must set a password through the standard recovery flow.")
            print()
            print("Пользователи:")
            print(" - tutor:   demo_tutor")
            print(" - student: demo_student_1")
            print(" - student: demo_student_2")
            print(" - parent:  demo_parent_1")
            print(" - parent:  demo_parent_2")
            print()
            print("Связи:")
            print(" - demo_parent_1 -> demo_student_1 (FamilyTie)")
            print(" - demo_parent_2 -> demo_student_2 (FamilyTie)")
            print(" - demo_tutor teaches both students (Enrollment)")
            print()
            print("Уроки созданы для обоих учеников (completed / in_progress / planned).")
            print("Группа: DEMO · Информатика ЕГЭ")
            print("=" * 72)
            return 0
        except Exception as e:
            db.session.rollback()
            print("❌ Failed to seed demo data:", e)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())

