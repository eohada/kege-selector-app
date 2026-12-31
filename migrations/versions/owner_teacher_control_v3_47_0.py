"""Expand-only migration for v3.47.0: TeacherProfile status/limit, Lesson cancellation initiator, teacher_rates, teacher_payouts.

Revision ID: owner_teacher_control_v3_47_0
Revises: teacher_ux_multisubject_v3_46_0
Create Date: 2027-01-01 05:55:00.000000
"""
from alembic import op
import sqlalchemy as sa


revision = 'owner_teacher_control_v3_47_0'
down_revision = 'teacher_ux_multisubject_v3_46_0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if 'TeacherProfiles' in tables:
        cols = {c['name'] for c in inspector.get_columns('TeacherProfiles')}
        if 'employment_status' not in cols:
            op.add_column(
                'TeacherProfiles',
                sa.Column('employment_status', sa.String(length=30), nullable=False, server_default='active'),
            )
            op.create_index('ix_teacher_profiles_employment_status', 'TeacherProfiles', ['employment_status'])
        if 'max_students_limit' not in cols:
            op.add_column('TeacherProfiles', sa.Column('max_students_limit', sa.Integer(), nullable=True))

    if 'Lessons' in tables:
        cols = {c['name'] for c in inspector.get_columns('Lessons')}
        if 'cancelled_by_role' not in cols:
            op.add_column('Lessons', sa.Column('cancelled_by_role', sa.String(length=30), nullable=True))
            op.create_index('ix_lessons_cancelled_by_role', 'Lessons', ['cancelled_by_role'])
        if 'cancelled_by_user_id' not in cols:
            op.add_column('Lessons', sa.Column('cancelled_by_user_id', sa.Integer(), nullable=True))
            op.create_index('ix_lessons_cancelled_by_user_id', 'Lessons', ['cancelled_by_user_id'])

    if 'teacher_rates' not in tables:
        op.create_table(
            'teacher_rates',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('subject', sa.String(length=100), nullable=True),
            sa.Column('exam_type', sa.String(length=50), nullable=True),
            sa.Column('lesson_format', sa.String(length=30), nullable=True),
            sa.Column('rate_rub', sa.Integer(), nullable=False),
            sa.Column('rate_unit', sa.String(length=20), nullable=False, server_default='lesson'),
            sa.Column('effective_from', sa.Date(), nullable=False),
            sa.Column('is_active', sa.Boolean(), nullable=False, server_default=sa.text('true')),
            sa.Column('notes', sa.Text(), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_teacher_rates_teacher_id', 'teacher_rates', ['teacher_id'])

    if 'teacher_payouts' not in tables:
        op.create_table(
            'teacher_payouts',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('teacher_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('period_start', sa.Date(), nullable=False),
            sa.Column('period_end', sa.Date(), nullable=False),
            sa.Column('lessons_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('minutes_total', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('base_amount_rub', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('adjustment_rub', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('adjustment_note', sa.Text(), nullable=True),
            sa.Column('total_amount_rub', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('status', sa.String(length=20), nullable=False, server_default='draft'),
            sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('created_by_user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index('ix_teacher_payouts_teacher_id', 'teacher_payouts', ['teacher_id'])
        op.create_index('ix_teacher_payouts_status', 'teacher_payouts', ['status'])
        op.create_index('ix_teacher_payouts_period', 'teacher_payouts', ['period_start', 'period_end'])


def downgrade():
    # Expand-only policy: do not drop columns or tables in production downgrades.
    pass
