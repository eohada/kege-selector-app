"""Add teacher_student_notes table for per-teacher private student notes (v3.45.0, expand-only).

Revision ID: teacher_student_notes_v3_45_0
Revises: requests_inbox_v3_44_3
Create Date: 2027-01-01 01:15:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'teacher_student_notes_v3_45_0'
down_revision = 'requests_inbox_v3_44_3'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if 'teacher_student_notes' not in inspector.get_table_names():
        op.create_table(
            'teacher_student_notes',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('student_id', sa.Integer(), sa.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False),
            sa.Column('notes', sa.Text(), nullable=False, server_default=''),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint('teacher_id', 'student_id', name='uq_teacher_student_notes_pair'),
        )
        op.create_index('ix_teacher_student_notes_teacher_id', 'teacher_student_notes', ['teacher_id'])
        op.create_index('ix_teacher_student_notes_student_id', 'teacher_student_notes', ['student_id'])


def downgrade():
    # Expand-only policy: do not drop production data tables on downgrade.
    pass
