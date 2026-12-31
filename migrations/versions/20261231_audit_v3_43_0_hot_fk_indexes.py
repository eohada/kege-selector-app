"""Audit v3.43.0: add missing hot FK and filter indexes (expand-only)

Revision ID: audit_v3_43_0_hot_fk_indexes
Revises: telegram_public_support_20261222
Create Date: 2026-12-31
"""
from alembic import op
import sqlalchemy as sa


revision = 'audit_v3_43_0_hot_fk_indexes'
down_revision = 'telegram_public_support_20261222'
branch_labels = None
depends_on = None


HOT_INDEXES = [
    ('ix_answers_assignment_task_id', 'Answers', 'assignment_task_id'),
    ('ix_assignments_created_by_id', 'Assignments', 'created_by_id'),
    ('ix_assignments_lesson_id', 'Assignments', 'lesson_id'),
    ('ix_enrollments_student_id', 'Enrollments', 'student_id'),
    ('ix_enrollments_tutor_id', 'Enrollments', 'tutor_id'),
    ('ix_enrollments_status', 'Enrollments', 'status'),
    ('ix_family_ties_student_id', 'FamilyTies', 'student_id'),
    ('ix_lesson_tasks_lesson_id', 'LessonTasks', 'lesson_id'),
    ('ix_lesson_tasks_task_id', 'LessonTasks', 'task_id'),
    ('ix_lesson_tasks_status', 'LessonTasks', 'status'),
    ('ix_students_mentor_id', 'Students', 'mentor_id'),
    ('ix_submissions_assignment_id', 'Submissions', 'assignment_id'),
    ('ix_submissions_student_id', 'Submissions', 'student_id'),
    ('ix_submissions_status', 'Submissions', 'status'),
    ('ix_submission_comments_submission_id', 'SubmissionComments', 'submission_id'),
    ('ix_submission_comments_author_id', 'SubmissionComments', 'author_id'),
    ('ix_task_templates_created_by', 'TaskTemplates', 'created_by'),
    ('ix_task_templates_course_id', 'TaskTemplates', 'course_id'),
    ('ix_template_tasks_template_id', 'TemplateTasks', 'template_id'),
    ('ix_template_tasks_task_id', 'TemplateTasks', 'task_id'),
    ('ix_usage_history_task_fk', 'UsageHistory', 'task_fk'),
    ('ix_skipped_tasks_task_fk', 'SkippedTasks', 'task_fk'),
    ('ix_course_timeline_blocks_course_id', 'CourseTimelineBlocks', 'course_id'),
    ('ix_teacher_students_status', 'teacher_students', 'status'),
    ('ix_qa_comments_task_id', 'qa_comments', 'task_id'),
    ('ix_qa_tasks_status', 'qa_tasks', 'status'),
    ('ix_qa_tasks_reporter_id', 'qa_tasks', 'reporter_id'),
    ('ix_qa_tasks_assignee_id', 'qa_tasks', 'assignee_id'),
    ('ix_qa_test_runs_status', 'qa_test_runs', 'status'),
    ('ix_timespace_pe_calendar_id', 'timespace_personal_events', 'calendar_id'),
    ('ix_timespace_pe_status', 'timespace_personal_events', 'status'),
    ('ix_timespace_pt_calendar_id', 'timespace_personal_tasks', 'calendar_id'),
    ('ix_timespace_pt_status', 'timespace_personal_tasks', 'status'),
    ('ix_timespace_ro_owner_user_id', 'timespace_reminder_outbox', 'owner_user_id'),
    ('ix_timespace_ro_schedule_id', 'timespace_reminder_outbox', 'schedule_id'),
]


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())
    dialect = bind.dialect.name
    for idx_name, table_name, col_name in HOT_INDEXES:
        if table_name not in existing_tables:
            continue
        cols = {c['name'] for c in insp.get_columns(table_name)}
        if col_name not in cols:
            continue
        if dialect == 'postgresql':
            op.execute(
                sa.text(
                    f'CREATE INDEX IF NOT EXISTS {_quote_ident(idx_name)} '
                    f'ON {_quote_ident(table_name)} ({_quote_ident(col_name)})'
                )
            )
        else:
            op.execute(
                sa.text(
                    f'CREATE INDEX IF NOT EXISTS {_quote_ident(idx_name)} '
                    f'ON {_quote_ident(table_name)} ({_quote_ident(col_name)})'
                )
            )


def downgrade():
    # Expand-only safety: no destructive drops in automated downgrade.
    pass
