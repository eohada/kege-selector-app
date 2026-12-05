"""Verify a Pocket OS lesson is owned by the configured synthetic QA pair."""
from __future__ import annotations

import argparse
import os
import sys

from scripts.pocket_os_fixture_guard import FixtureOwnershipError, verify_fixture_ownership
from scripts.safety_gate import database_identity, require_configured_mutation_target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lesson-id', required=True, type=int)
    parser.add_argument('--teacher', required=True)
    parser.add_argument('--student', required=True)
    args = parser.parse_args(argv)

    environment = (os.environ.get('ENVIRONMENT') or '').strip().lower()
    if environment not in {'local', 'development', 'dev', 'test', 'testing', 'sandbox'}:
        raise FixtureOwnershipError('Pocket OS fixture checks are limited to local/test environments.')
    if os.environ.get('BOOSTUDY_ALLOW_QA_FIXTURE_MUTATIONS') != '1':
        raise FixtureOwnershipError('Explicit QA fixture opt-in is required.')
    if os.environ.get('BOOSTUDY_SKIP_DATABASE_BOOTSTRAP') != '1':
        raise FixtureOwnershipError('Database bootstrap must be disabled for the read-only ownership check.')
    if os.environ.get('BOOSTUDY_BACKGROUND_WORKERS_ENABLED') != '0':
        raise FixtureOwnershipError('Background workers must be disabled for the ownership check.')

    database_url = os.environ.get('DATABASE_URL', '')
    identity = require_configured_mutation_target(database_url, script_name='Pocket OS fixture check')
    expected_lesson = os.environ.get('BOOSTUDY_QA_FIXTURE_LESSON_ID', '')
    expected_teacher = os.environ.get('BOOSTUDY_QA_TEACHER_USERNAME', '')
    expected_student = os.environ.get('BOOSTUDY_QA_STUDENT_USERNAME', '')
    expected_confirmation = f'lesson:{args.lesson_id};database:{identity}'
    if (
        not expected_lesson.isdigit()
        or int(expected_lesson) != args.lesson_id
        or expected_teacher != args.teacher
        or expected_student != args.student
        or os.environ.get('BOOSTUDY_QA_CONFIRM_FIXTURE') != expected_confirmation
    ):
        raise FixtureOwnershipError('Exact lesson, synthetic accounts, and database confirmation must match.')

    from app import create_app
    from app.models import User, db
    from core.db_models import Lesson, Student

    app = create_app({'TESTING': True, 'SKIP_DATABASE_BOOTSTRAP': True})
    configured_identity = database_identity(app.config.get('SQLALCHEMY_DATABASE_URI', ''))
    aliases = lambda value: value.replace('postgres://', 'postgresql://', 1)
    if aliases(configured_identity) != aliases(identity):
        raise FixtureOwnershipError('Application database target differs from the explicitly approved fixture.')

    with app.app_context():
        teacher = User.query.filter_by(username=args.teacher).one_or_none()
        student_user = User.query.filter_by(username=args.student).one_or_none()
        student_profile = Student.query.filter_by(user_id=getattr(student_user, 'id', None)).one_or_none()
        lesson = db.session.get(Lesson, args.lesson_id)
        verify_fixture_ownership(
            lesson=lesson,
            teacher_user=teacher,
            student_user=student_user,
            student_profile=student_profile,
            expected_teacher_username=args.teacher,
            expected_student_username=args.student,
        )
        db.session.rollback()

    print('Pocket OS lesson ownership verified for the configured synthetic QA pair.')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except FixtureOwnershipError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
