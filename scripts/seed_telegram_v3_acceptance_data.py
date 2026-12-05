"""
Seed isolated synthetic data for BooStudy Telegram Bot V3 acceptance testing.
The fixture accounts receive database-generated IDs and never carry a live Telegram chat ID.
Idempotent and safe: does not alter non-QA users or unrelated relations.
"""
import os
import secrets
import sys

os.environ["BOOSTUDY_BACKGROUND_WORKERS_ENABLED"] = "0"

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if root not in sys.path:
    sys.path.insert(0, root)

from datetime import datetime, timedelta, timezone
from wsgi import app
from scripts.safety_gate import require_configured_mutation_target
from app.models import (
    db, User, UserProfile, UserRole, Student, Lesson,
    Assignment, Submission, FamilyTie
)
from core.db_models import BugReport


def _ensure_qa_user(username, role):
    user = User.query.filter_by(username=username).first()
    if user:
        if user.role != role or not user.is_qa_pool or not user.is_demo_user:
            raise RuntimeError(f"Refusing to reuse {username}: it is not the expected QA fixture")
        user.is_active = True
        return user

    user = User(
        username=username,
        role=role,
        is_active=True,
        is_qa_pool=True,
        is_demo_user=True,
        must_change_password=True,
    )
    user.set_password(secrets.token_urlsafe(32))
    db.session.add(user)
    db.session.flush()
    return user


def _ensure_student_profile(user, name, mentor_id):
    student = Student.query.filter_by(user_id=user.id).first()
    created = student is None
    if not student:
        student = Student(
            user_id=user.id,
            name=name,
            category="ЕГЭ",
            is_active=True,
            mentor_id=mentor_id,
        )
        db.session.add(student)
        db.session.flush()
    else:
        student.is_active = True
        student.mentor_id = mentor_id
    return student, created


def _ensure_local_qa_profile(user):
    profile = user.profile or UserProfile.query.filter_by(user_id=user.id).first()
    if not profile:
        profile = UserProfile(user_id=user.id, telegram_chat_id=None, timezone='Europe/Moscow')
        db.session.add(profile)
    else:
        profile.telegram_chat_id = None
        profile.timezone = 'Europe/Moscow'
    return profile


def seed_acceptance_data():
    with app.app_context():
        require_configured_mutation_target(app.config['SQLALCHEMY_DATABASE_URI'], script_name="seed_telegram_v3_acceptance_data.py")
        print("[*] Starting Bot V3 acceptance test data seed...")
        now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

        creator = _ensure_qa_user("qa_bot_v3_creator", "teacher")
        child_one = _ensure_qa_user("qa_bot_v3_student_one", "student")
        child_two = _ensure_qa_user("qa_bot_v3_student_two", "student")
        creator_student, creator_student_created = _ensure_student_profile(
            creator,
            "QA Bot V3 Creator Student",
            creator.id,
        )
        child_one_student, child_one_student_created = _ensure_student_profile(
            child_one,
            "QA Bot V3 Student One",
            creator.id,
        )
        child_two_student, child_two_student_created = _ensure_student_profile(
            child_two,
            "QA Bot V3 Student Two",
            creator.id,
        )
        
        manifest = {
            "seeded_at": now_utc.isoformat(),
            "target_user_id": creator.id,
            "fixture_user_ids": {
                "creator": creator.id,
                "student_one": child_one.id,
                "student_two": child_two.id,
            },
            "user_roles_added": [],
            "students_created": [],
            "student_profile_ids": [],
            "lessons": [],
            "assignments": [],
            "submissions": [],
            "family_ties": [],
            "bug_reports": []
        }

        # 1. Give the synthetic Creator account the Bot V3 roles.
        for role_name in ("teacher", "admin", "parent", "student"):
            existing_ur = UserRole.query.filter_by(user_id=creator.id, role=role_name).first()
            if not existing_ur:
                db.session.add(UserRole(user_id=creator.id, role=role_name))
                manifest["user_roles_added"].append({"user_id": creator.id, "role": role_name})
                print(f"[+] Added role '{role_name}' to synthetic Creator")
        
        # Keep every fixture account detached from real Telegram destinations.
        for fixture_user in (creator, child_one, child_two):
            _ensure_local_qa_profile(fixture_user)
        
        student_profiles = (
            (creator_student, creator_student_created),
            (child_one_student, child_one_student_created),
            (child_two_student, child_two_student_created),
        )
        manifest["students_created"].extend(
            student.student_id for student, created in student_profiles if created
        )
        manifest["student_profile_ids"].extend(
            student.student_id for student, _created in student_profiles
        )
        
        # 3. Lessons for the synthetic Teacher TODAY and upcoming.
        # Today Lesson 1: in 2 hours
        l1_start = now_utc + timedelta(hours=2)
        l1 = Lesson.query.filter_by(teacher_id=creator.id, topic="ЕГЭ Информатика: Графы и поиск в глубину (Задание 27)").first()
        if not l1:
            l1 = Lesson(
                teacher_id=creator.id,
                student_id=creator_student.student_id,
                topic="ЕГЭ Информатика: Графы и поиск в глубину (Задание 27)",
                lesson_date=l1_start,
                duration=90,
                status="planned"
            )
            db.session.add(l1)
            db.session.flush()
            print("[+] Added Teacher Lesson 1 today")
        else:
            l1.lesson_date = l1_start
            l1.status = "planned"
        manifest["lessons"].append(l1.lesson_id)

        # Today Lesson 2: in 5 hours
        l2_start = now_utc + timedelta(hours=5)
        l2 = Lesson.query.filter_by(teacher_id=creator.id, topic="ОГЭ Информатика: Системы счисления и логика").first()
        if not l2:
            l2 = Lesson(
                teacher_id=creator.id,
                student_id=child_one_student.student_id,
                topic="ОГЭ Информатика: Системы счисления и логика",
                lesson_date=l2_start,
                duration=60,
                status="planned"
            )
            db.session.add(l2)
            db.session.flush()
            print("[+] Added Teacher Lesson 2 today")
        else:
            l2.lesson_date = l2_start
            l2.status = "planned"
        manifest["lessons"].append(l2.lesson_id)

        # Cancelled Lesson
        l_canc = Lesson.query.filter_by(teacher_id=creator.id, topic="Индивидуальная консультация (отменена)").first()
        if not l_canc:
            l_canc = Lesson(
                teacher_id=creator.id,
                student_id=child_two_student.student_id,
                topic="Индивидуальная консультация (отменена)",
                lesson_date=now_utc - timedelta(days=1),
                duration=45,
                status="cancelled"
            )
            db.session.add(l_canc)
            db.session.flush()
            print("[+] Added Cancelled Lesson")
        manifest["lessons"].append(l_canc.lesson_id)

        # 4. Assignments & Submissions for the synthetic Creator student.
        # A) Active assignment with future deadline
        a_active = Assignment.query.filter_by(created_by_id=creator.id, title="Лабораторная работа: Бинарные деревья поиска").first()
        if not a_active:
            a_active = Assignment(
                created_by_id=creator.id,
                assignment_type='homework',
                title="Лабораторная работа: Бинарные деревья поиска",
                description="Реализовать балансировку АВЛ-дерева и поиск k-го минимума на Python.",
                deadline=now_utc + timedelta(days=3),
                is_active=True
            )
            db.session.add(a_active)
            db.session.flush()
        manifest["assignments"].append(a_active.assignment_id)
        
        sub_active = Submission.query.filter_by(assignment_id=a_active.assignment_id, student_id=creator_student.student_id).first()
        if not sub_active:
            sub_active = Submission(
                assignment_id=a_active.assignment_id,
                student_id=creator_student.student_id,
                status="ASSIGNED"
            )
            db.session.add(sub_active)
            db.session.flush()
            print("[+] Added active assignment for synthetic Creator student")
        manifest["submissions"].append(sub_active.submission_id)

        # B) Overdue assignment
        a_overdue = Assignment.query.filter_by(created_by_id=creator.id, title="Практикум №14: Позиционные системы счисления").first()
        if not a_overdue:
            a_overdue = Assignment(
                created_by_id=creator.id,
                assignment_type='homework',
                title="Практикум №14: Позиционные системы счисления",
                description="Решить 10 авторских задач на перевод чисел между основаниями 7, 12 и 16.",
                deadline=now_utc - timedelta(days=2),
                is_active=True
            )
            db.session.add(a_overdue)
            db.session.flush()
        manifest["assignments"].append(a_overdue.assignment_id)
        
        sub_overdue = Submission.query.filter_by(assignment_id=a_overdue.assignment_id, student_id=creator_student.student_id).first()
        if not sub_overdue:
            sub_overdue = Submission(
                assignment_id=a_overdue.assignment_id,
                student_id=creator_student.student_id,
                status="ASSIGNED"
            )
            db.session.add(sub_overdue)
            db.session.flush()
            print("[+] Added overdue assignment for synthetic Creator student")
        manifest["submissions"].append(sub_overdue.submission_id)

        # C) Submitted assignment (on review)
        a_submitted = Assignment.query.filter_by(created_by_id=creator.id, title="Решение варианта №102 КЕГЭ 2026").first()
        if not a_submitted:
            a_submitted = Assignment(
                created_by_id=creator.id,
                assignment_type='homework',
                title="Решение варианта №102 КЕГЭ 2026",
                description="Полный пробный экзамен КЕГЭ. Время выполнения: 3 часа 55 минут.",
                deadline=now_utc + timedelta(days=1),
                is_active=True
            )
            db.session.add(a_submitted)
            db.session.flush()
        manifest["assignments"].append(a_submitted.assignment_id)
        
        sub_submitted = Submission.query.filter_by(assignment_id=a_submitted.assignment_id, student_id=creator_student.student_id).first()
        if not sub_submitted:
            sub_submitted = Submission(
                assignment_id=a_submitted.assignment_id,
                student_id=creator_student.student_id,
                status="SUBMITTED",
                submitted_at=now_utc - timedelta(hours=4)
            )
            db.session.add(sub_submitted)
            db.session.flush()
            print("[+] Added submitted assignment for synthetic Creator student")
        manifest["submissions"].append(sub_submitted.submission_id)

        # D) Checked assignment with score and comment
        a_checked = Assignment.query.filter_by(created_by_id=creator.id, title="Контрольная работа №2: Динамическое программирование").first()
        if not a_checked:
            a_checked = Assignment(
                created_by_id=creator.id,
                assignment_type='homework',
                title="Контрольная работа №2: Динамическое программирование",
                description="Задачи на одномерную и двумерную динамику, рюкзак и НВП.",
                deadline=now_utc - timedelta(days=5),
                is_active=True
            )
            db.session.add(a_checked)
            db.session.flush()
        manifest["assignments"].append(a_checked.assignment_id)
        
        sub_checked = Submission.query.filter_by(assignment_id=a_checked.assignment_id, student_id=creator_student.student_id).first()
        if not sub_checked:
            sub_checked = Submission(
                assignment_id=a_checked.assignment_id,
                student_id=creator_student.student_id,
                status="CHECKED",
                submitted_at=now_utc - timedelta(days=4),
                graded_at=now_utc - timedelta(days=3),
                results_published_at=now_utc - timedelta(days=3),
                total_score=24,
                max_score=25,
                percentage=96,
                teacher_feedback="Отличная оптимизация памяти в задаче №3! В коде учтены все крайние случаи."
            )
            db.session.add(sub_checked)
            db.session.flush()
            print("[+] Added checked assignment for synthetic Creator student")
        manifest["submissions"].append(sub_checked.submission_id)

        # 5. Confirmed FamilyTie records use generated synthetic user IDs.
        tie = FamilyTie.query.filter_by(parent_id=creator.id, student_id=child_one.id).first()
        if not tie:
            tie = FamilyTie(parent_id=creator.id, student_id=child_one.id, is_confirmed=True)
            db.session.add(tie)
            print("[+] Added confirmed FamilyTie: synthetic Creator -> QA Student One")
        else:
            tie.is_confirmed = True
        manifest["family_ties"].append({"parent_id": creator.id, "student_id": child_one.id})

        # Also add a second confirmed tie to test multi-child parent
        tie2 = FamilyTie.query.filter_by(parent_id=creator.id, student_id=child_two.id).first()
        if not tie2:
            tie2 = FamilyTie(parent_id=creator.id, student_id=child_two.id, is_confirmed=True)
            db.session.add(tie2)
            print("[+] Added second confirmed FamilyTie: synthetic Creator -> QA Student Two")
        else:
            tie2.is_confirmed = True
        manifest["family_ties"].append({"parent_id": creator.id, "student_id": child_two.id})

        # 6. Operational Bug Report for Admin testing
        bug = BugReport.query.filter_by(reporter_id=creator.id, title="Тестовый инцидент: Оптимизация рендеринга формул").first()
        if not bug:
            bug = BugReport(
                reporter_id=creator.id,
                title="Тестовый инцидент: Оптимизация рендеринга формул",
                description="Проверить отображение KaTeX в заданиях №19-21.",
                severity="low",
                status="IN_PROGRESS"
            )
            db.session.add(bug)
            db.session.flush()
            print("[+] Added operational bug report for Admin panel")
        manifest["bug_reports"].append(bug.id)

        db.session.commit()

        # Save manifest
        manifest_path = os.path.join(root, 'instance', 'telegram_acceptance_seed_manifest.json')
        os.makedirs(os.path.dirname(manifest_path), exist_ok=True)
        import json
        with open(manifest_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
        print(f"[✓] Manifest saved to {manifest_path}")
        print("[✓] All Bot V3 acceptance test data successfully seeded!")

if __name__ == '__main__':
    seed_acceptance_data()
