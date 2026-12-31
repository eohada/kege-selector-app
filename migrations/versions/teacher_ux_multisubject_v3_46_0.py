"""Expand-only migration for v3.46.0: teacher_todos, ExamCourses.subject_id, TeacherProfiles fields, InviteLinks.subject.

Revision ID: teacher_ux_multisubject_v3_46_0
Revises: teacher_student_notes_v3_45_0
Create Date: 2027-01-01 01:45:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'teacher_ux_multisubject_v3_46_0'
down_revision = 'teacher_student_notes_v3_45_0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if 'teacher_todos' not in tables:
        op.create_table(
            'teacher_todos',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('title', sa.String(length=300), nullable=False),
            sa.Column('is_done', sa.Boolean(), nullable=False, server_default=sa.text('false')),
            sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_teacher_todos_teacher_id', 'teacher_todos', ['teacher_id'])

    if 'ExamCourses' in tables:
        cols = {c['name'] for c in inspector.get_columns('ExamCourses')}
        if 'subject_id' not in cols:
            op.add_column('ExamCourses', sa.Column('subject_id', sa.Integer(), nullable=True))
            op.create_index('ix_exam_courses_subject_id', 'ExamCourses', ['subject_id'])

    if 'TeacherProfiles' in tables:
        cols = {c['name'] for c in inspector.get_columns('TeacherProfiles')}
        if 'subjects_json' not in cols:
            op.add_column('TeacherProfiles', sa.Column('subjects_json', sa.Text(), nullable=True))
        if 'payout_details' not in cols:
            op.add_column('TeacherProfiles', sa.Column('payout_details', sa.Text(), nullable=True))
        if 'default_rate_rub' not in cols:
            op.add_column('TeacherProfiles', sa.Column('default_rate_rub', sa.Integer(), nullable=True))

    if 'InviteLinks' in tables:
        cols = {c['name'] for c in inspector.get_columns('InviteLinks')}
        if 'subject' not in cols:
            op.add_column('InviteLinks', sa.Column('subject', sa.String(length=120), nullable=True))


def downgrade():
    # Expand-only policy: do not drop production columns or tables on downgrade.
    pass
