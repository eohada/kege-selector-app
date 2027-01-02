"""Expand-only migration for v3.50.0: LessonRescheduleEvent, DiagnosticCheckpointLink, extended checkpoints & gradebook.

Revision ID: analytics_360_v3_50_0
Revises: owner_teacher_control_v3_47_0
Create Date: 2027-01-02 20:55:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'analytics_360_v3_50_0'
down_revision = 'owner_teacher_control_v3_47_0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if 'lesson_reschedule_events' not in tables:
        op.create_table(
            'lesson_reschedule_events',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('Lessons.lesson_id', ondelete='CASCADE'), nullable=False),
            sa.Column('student_id', sa.Integer(), sa.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False),
            sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('old_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('new_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('initiated_by_role', sa.String(length=30), nullable=False, server_default='teacher'),
            sa.Column('initiated_by_user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('reason', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_lesson_reschedule_events_lesson_id', 'lesson_reschedule_events', ['lesson_id'])
        op.create_index('ix_lesson_reschedule_events_student_id', 'lesson_reschedule_events', ['student_id'])
        op.create_index('ix_lesson_reschedule_events_teacher_id', 'lesson_reschedule_events', ['teacher_id'])
        op.create_index('ix_lesson_reschedule_events_created_at', 'lesson_reschedule_events', ['created_at'])

    if 'StudentDiagnosticCheckpoints' in tables:
        cols = {c['name'] for c in inspector.get_columns('StudentDiagnosticCheckpoints')}
        add_cols = [
            ('course_id', sa.Column('course_id', sa.Integer(), sa.ForeignKey('ExamCourses.id', ondelete='SET NULL'), nullable=True)),
            ('title', sa.Column('title', sa.String(length=200), nullable=True)),
            ('target_score', sa.Column('target_score', sa.Integer(), nullable=True)),
            ('predicted_score', sa.Column('predicted_score', sa.Integer(), nullable=True)),
            ('score_value', sa.Column('score_value', sa.Float(), nullable=True)),
            ('max_score', sa.Column('max_score', sa.Float(), nullable=True)),
            ('grade_text', sa.Column('grade_text', sa.String(length=50), nullable=True)),
            ('teacher_comment', sa.Column('teacher_comment', sa.Text(), nullable=True)),
        ]
        for col_name, col_def in add_cols:
            if col_name not in cols:
                op.add_column('StudentDiagnosticCheckpoints', col_def)
        existing_idx = {i['name'] for i in inspector.get_indexes('StudentDiagnosticCheckpoints')}
        if 'ix_student_diagnostic_checkpoints_course_id' not in existing_idx:
            op.create_index('ix_student_diagnostic_checkpoints_course_id', 'StudentDiagnosticCheckpoints', ['course_id'])

    if 'diagnostic_checkpoint_links' not in tables:
        op.create_table(
            'diagnostic_checkpoint_links',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('checkpoint_id', sa.Integer(), sa.ForeignKey('StudentDiagnosticCheckpoints.checkpoint_id', ondelete='CASCADE'), nullable=False),
            sa.Column('assignment_id', sa.Integer(), sa.ForeignKey('Assignments.assignment_id', ondelete='SET NULL'), nullable=True),
            sa.Column('task_id', sa.Integer(), sa.ForeignKey('Tasks.task_id', ondelete='SET NULL'), nullable=True),
            sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('Lessons.lesson_id', ondelete='SET NULL'), nullable=True),
            sa.Column('gradebook_entry_id', sa.Integer(), sa.ForeignKey('GradebookEntries.entry_id', ondelete='SET NULL'), nullable=True),
            sa.Column('task_number', sa.Integer(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_diagnostic_checkpoint_links_checkpoint_id', 'diagnostic_checkpoint_links', ['checkpoint_id'])
        op.create_index('ix_diagnostic_checkpoint_links_assignment_id', 'diagnostic_checkpoint_links', ['assignment_id'])
        op.create_index('ix_diagnostic_checkpoint_links_task_id', 'diagnostic_checkpoint_links', ['task_id'])
        op.create_index('ix_diagnostic_checkpoint_links_lesson_id', 'diagnostic_checkpoint_links', ['lesson_id'])
        op.create_index('ix_diagnostic_checkpoint_links_gradebook_entry_id', 'diagnostic_checkpoint_links', ['gradebook_entry_id'])
        op.create_index('ix_diagnostic_checkpoint_links_task_number', 'diagnostic_checkpoint_links', ['task_number'])

    if 'GradebookEntries' in tables:
        cols = {c['name'] for c in inspector.get_columns('GradebookEntries')}
        for col_name, col_def in [
            ('assignment_id', sa.Column('assignment_id', sa.Integer(), sa.ForeignKey('Assignments.assignment_id', ondelete='SET NULL'), nullable=True)),
            ('checkpoint_id', sa.Column('checkpoint_id', sa.Integer(), sa.ForeignKey('StudentDiagnosticCheckpoints.checkpoint_id', ondelete='SET NULL'), nullable=True)),
            ('task_id', sa.Column('task_id', sa.Integer(), sa.ForeignKey('Tasks.task_id', ondelete='SET NULL'), nullable=True)),
        ]:
            if col_name not in cols:
                op.add_column('GradebookEntries', col_def)
        existing_idx = {i['name'] for i in inspector.get_indexes('GradebookEntries')}
        for idx_name, col_name in [
            ('ix_gradebook_entries_assignment_id', 'assignment_id'),
            ('ix_gradebook_entries_checkpoint_id', 'checkpoint_id'),
            ('ix_gradebook_entries_task_id', 'task_id'),
        ]:
            if idx_name not in existing_idx:
                op.create_index(idx_name, 'GradebookEntries', [col_name])


def downgrade():
    # Expand-only policy: do not drop columns or tables in production downgrades.
    pass
