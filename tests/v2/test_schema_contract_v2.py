import importlib.util
import pytest

pytestmark = pytest.mark.live_infra
from pathlib import Path

import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.models import db
from app.utils.schema_contract import schema_contract_report
from app.utils import schema_contract as schema_contract_module


def test_schema_audit_accepts_complete_mapped_schema(app):
    with app.app_context():
        report = schema_contract_report(app)
        assert report['ok'] is True
        assert report['issues'] == []


def test_schema_audit_detects_missing_teacher_student_table(app):
    with app.app_context():
        db.session.execute(text('DROP TABLE teacher_students'))
        db.session.commit()

        report = schema_contract_report(app)
        assert {'kind': 'table', 'table': 'teacher_students', 'name': 'teacher_students'} in report['issues']


def test_readiness_caches_success_only_for_configured_interval(app, monkeypatch):
    with app.app_context():
        app.extensions.pop('schema_contract_readiness_cache', None)
        app.config['SQLALCHEMY_DATABASE_URI'] = 'postgresql://readiness-test'
        app.config['SCHEMA_CONTRACT_READINESS_CACHE_SECONDS'] = 10
        clock = [100.0]
        calls = []

        monkeypatch.setattr(schema_contract_module, 'monotonic', lambda: clock[0])
        monkeypatch.setattr(
            schema_contract_module,
            'schema_contract_report',
            lambda _app: calls.append(clock[0]) or {'ok': True, 'issues': []},
        )

        assert schema_contract_module.schema_contract_is_ready() is True
        clock[0] = 105.0
        assert schema_contract_module.schema_contract_is_ready() is True
        assert calls == [100.0]

        clock[0] = 111.0
        assert schema_contract_module.schema_contract_is_ready() is True
        assert calls == [100.0, 111.0]


def test_schema_readiness_rechecks_failures_immediately(app, monkeypatch):
    with app.app_context():
        app.extensions.pop('schema_contract_readiness_cache', None)
        app.config['SQLALCHEMY_DATABASE_URI'] = 'postgresql://readiness-test'
        app.config['SCHEMA_CONTRACT_READINESS_CACHE_SECONDS'] = 15
        reports = iter((False, True))

        monkeypatch.setattr(
            schema_contract_module,
            'schema_contract_report',
            lambda _app: {'ok': next(reports), 'issues': []},
        )

        assert schema_contract_module.schema_contract_is_ready() is False
        assert schema_contract_module.schema_contract_is_ready() is True


def test_profile_onboarding_migration_is_safe_after_schema_bootstrap():
    """The schema bootstrap may have created this newer column already."""
    project_root = Path(__file__).resolve().parents[2]
    migration_path = project_root / 'migrations' / 'versions' / 'f8c9d0e1f2a3_profile_onboarding_state.py'
    spec = importlib.util.spec_from_file_location('profile_onboarding_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(migration)

    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(text(
            'CREATE TABLE "UserProfiles" '
            '(id INTEGER PRIMARY KEY, profile_onboarding_completed_at DATETIME)'
        ))
        connection.execute(text(
            'CREATE INDEX ix_UserProfiles_profile_onboarding_completed_at '
            'ON "UserProfiles" (profile_onboarding_completed_at)'
        ))
        migration.op = Operations(MigrationContext.configure(connection))

        migration.upgrade()
        migration.upgrade()

        columns = {item['name'] for item in sa.inspect(connection).get_columns('UserProfiles')}
        index_names = {item['name'] for item in sa.inspect(connection).get_indexes('UserProfiles')}

    assert 'profile_onboarding_completed_at' in columns
    assert 'ix_UserProfiles_profile_onboarding_completed_at' in index_names


def test_schema_bootstrap_then_onboarding_migration_on_empty_database(app):
    """A fresh recovery path must not fail after bootstrap created current columns."""
    project_root = Path(__file__).resolve().parents[2]

    def load_migration(filename, module_name):
        spec = importlib.util.spec_from_file_location(
            module_name,
            project_root / 'migrations' / 'versions' / filename,
        )
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)
        return module

    bootstrap = load_migration('f7b8c9d0e1f2_schema_contract_bootstrap.py', 'schema_bootstrap_migration')
    legacy_tg = load_migration('887752e658f5_add_telegram_username_discord_id_cover_.py', 'legacy_tg_migration_after_bootstrap')
    onboarding = load_migration('f8c9d0e1f2a3_profile_onboarding_state.py', 'profile_onboarding_migration_after_bootstrap')
    promo_usage = load_migration('f9d0e1f2a3b4_promocode_usage_unique.py', 'promocode_usage_migration_after_bootstrap')
    referral_usage = load_migration('fa0b1c2d3e4f_referral_usage_unique.py', 'referral_usage_migration_after_bootstrap')
    engine = sa.create_engine('sqlite://')

    with app.app_context(), engine.begin() as connection:
        operations = Operations(MigrationContext.configure(connection))
        bootstrap.op = operations
        legacy_tg.op = operations
        onboarding.op = operations
        promo_usage.op = operations
        referral_usage.op = operations

        bootstrap.upgrade()
        legacy_tg.upgrade()
        onboarding.upgrade()
        promo_usage.upgrade()
        referral_usage.upgrade()

        columns = {item['name'] for item in sa.inspect(connection).get_columns('UserProfiles')}
        promo_constraints = {
            item['name'] for item in sa.inspect(connection).get_unique_constraints('PromoCodeUsage') if item.get('name')
        }
        referral_constraints = {
            item['name'] for item in sa.inspect(connection).get_unique_constraints('ReferralUsage') if item.get('name')
        }

    assert 'profile_onboarding_completed_at' in columns
    assert 'uq_promocode_usage_per_user' in promo_constraints
    assert 'uq_referral_usage_per_user' in referral_constraints


def test_course_lesson_skills_contract_migration():
    """Verify that rev_course_lesson_skills creates all missing columns, indexes and tables."""
    project_root = Path(__file__).resolve().parents[2]
    migration_path = project_root / 'migrations' / 'versions' / 'rev_course_lesson_skills.py'
    spec = importlib.util.spec_from_file_location('course_lesson_skills_contract_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(migration)

    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        # Create minimal pre-existing tables mimicking the DB state before this migration
        connection.execute(text('CREATE TABLE "Students" (student_id INTEGER PRIMARY KEY)'))
        connection.execute(text('CREATE TABLE "ExamSkills" (skill_id INTEGER PRIMARY KEY)'))
        connection.execute(text('CREATE TABLE "Courses" (course_id INTEGER PRIMARY KEY, student_id INTEGER)'))
        connection.execute(text('CREATE TABLE "CourseModules" (module_id INTEGER PRIMARY KEY)'))
        connection.execute(text('CREATE TABLE "Lessons" (lesson_id INTEGER PRIMARY KEY, student_id INTEGER)'))

        migration.op = Operations(MigrationContext.configure(connection))

        # First run: creates columns, tables, indexes
        migration.upgrade()
        # Second run: ensures idempotency (doesn't fail if already run)
        migration.upgrade()

        inspector = sa.inspect(connection)
        tables = set(inspector.get_table_names())
        assert 'lesson_skills' in tables
        assert 'lesson_attachments' in tables

        cm_cols = {c['name'] for c in inspector.get_columns('CourseModules')}
        assert 'is_control_exam' in cm_cols

        c_cols = {c['name'] for c in inspector.get_columns('Courses')}
        assert 'is_template' in c_cols
        assert 'parent_course_id' in c_cols

        es_cols = {c['name'] for c in inspector.get_columns('ExamSkills')}
        assert 'topic_code' in es_cols
        assert 'prerequisite_ids' in es_cols

        l_cols = {c['name'] for c in inspector.get_columns('Lessons')}
        assert 'lesson_format' in l_cols
        assert 'studio_scenario' in l_cols

        c_idx = {idx['name'] for idx in inspector.get_indexes('Courses')}
        assert 'ix_Courses_is_template' in c_idx
        assert 'ix_Courses_parent_course_id' in c_idx

        es_idx = {idx['name'] for idx in inspector.get_indexes('ExamSkills')}
        assert 'ix_ExamSkills_topic_code' in es_idx

        l_idx = {idx['name'] for idx in inspector.get_indexes('Lessons')}
        assert 'ix_Lessons_student_id' in l_idx

        la_idx = {idx['name'] for idx in inspector.get_indexes('lesson_attachments')}
        assert 'ix_lesson_attachments_lesson_id' in la_idx


def test_submission_ai_reviews_migration():
    """Verify that rev_submission_ai_reviews creates SubmissionAiReviews table, columns and indexes."""
    project_root = Path(__file__).resolve().parents[2]
    migration_path = project_root / 'migrations' / 'versions' / 'rev_submission_ai_reviews.py'
    spec = importlib.util.spec_from_file_location('submission_ai_reviews_migration', migration_path)
    migration = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(migration)

    engine = sa.create_engine('sqlite://')
    with engine.begin() as connection:
        connection.execute(text('CREATE TABLE "Users" (id INTEGER PRIMARY KEY)'))
        connection.execute(text('CREATE TABLE "Submissions" (submission_id INTEGER PRIMARY KEY)'))

        migration.op = Operations(MigrationContext.configure(connection))

        # First run: creates table and indexes
        migration.upgrade()
        # Second run: ensures idempotency
        migration.upgrade()

        inspector = sa.inspect(connection)
        tables = set(inspector.get_table_names())
        assert 'SubmissionAiReviews' in tables

        cols = {c['name'] for c in inspector.get_columns('SubmissionAiReviews')}
        expected_cols = {
            'id', 'submission_id', 'attempt_no', 'revision_no', 'submission_hash',
            'status', 'provider', 'model', 'suggested_total_points', 'confidence',
            'teacher_review_required', 'summary_for_teacher', 'skill_signals',
            'task_reviews', 'raw_response', 'error_code', 'error_message',
            'accepted_by_user_id', 'accepted_at', 'created_at', 'updated_at'
        }
        assert expected_cols.issubset(cols)

        indexes = {idx['name'] for idx in inspector.get_indexes('SubmissionAiReviews')}
        expected_indexes = {
            'ix_SubmissionAiReviews_submission_id',
            'ix_SubmissionAiReviews_attempt_no',
            'ix_SubmissionAiReviews_submission_hash',
            'ix_SubmissionAiReviews_status',
            'ix_submission_ai_review_lookup',
            'ix_submission_ai_review_hash'
        }
        assert expected_indexes.issubset(indexes)

        # Test downgrade
        migration.downgrade()
        inspector = sa.inspect(connection)
        assert 'SubmissionAiReviews' not in set(inspector.get_table_names())

