"""Expand-only migration: teacher_student_note_items (v3.50.3).

Revision ID: teacher_student_note_items_v3_50_3
Revises: analytics_360_v3_50_0
Create Date: 2027-01-02
"""
from alembic import op
import sqlalchemy as sa

revision = 'teacher_student_note_items_v3_50_3'
down_revision = 'analytics_360_v3_50_0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if 'teacher_student_note_items' not in insp.get_table_names():
        op.create_table(
            'teacher_student_note_items',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('student_id', sa.Integer(), sa.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False),
            sa.Column('body', sa.Text(), nullable=False, server_default=''),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
            sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index('ix_tsni_teacher_id', 'teacher_student_note_items', ['teacher_id'])
        op.create_index('ix_tsni_student_id', 'teacher_student_note_items', ['student_id'])


def downgrade():
    pass
