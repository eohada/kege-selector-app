"""Parent cabinet v3.44.0: balance_transactions, lesson_reschedule_requests, family_learning_comments.lesson_id (expand-only)

Revision ID: parent_cabinet_v3_44_0
Revises: audit_v3_43_0_hot_fk_indexes
Create Date: 2026-12-31
"""
from alembic import op
import sqlalchemy as sa


revision = 'parent_cabinet_v3_44_0'
down_revision = 'audit_v3_43_0_hot_fk_indexes'
branch_labels = None
depends_on = None


def _quote_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if 'balance_transactions' not in existing_tables:
        op.create_table(
            'balance_transactions',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('student_id', sa.Integer(), sa.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False),
            sa.Column('delta', sa.Integer(), nullable=False),
            sa.Column('balance_after', sa.Integer(), nullable=False),
            sa.Column('reason', sa.String(length=255), nullable=False, server_default=''),
            sa.Column('kind', sa.String(length=32), nullable=False, server_default='manual_adjust'),
            sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('Lessons.lesson_id', ondelete='SET NULL'), nullable=True),
            sa.Column('actor_user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )

    if 'lesson_reschedule_requests' not in existing_tables:
        op.create_table(
            'lesson_reschedule_requests',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('Lessons.lesson_id', ondelete='CASCADE'), nullable=False),
            sa.Column('student_id', sa.Integer(), sa.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False),
            sa.Column('requested_by_user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('requested_date', sa.DateTime(timezone=True), nullable=True),
            sa.Column('comment', sa.Text(), nullable=False, server_default=''),
            sa.Column('status', sa.String(length=24), nullable=False, server_default='pending'),
            sa.Column('teacher_response', sa.Text(), nullable=True),
            sa.Column('resolved_by_user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='SET NULL'), nullable=True),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        )

    if 'family_learning_comments' in existing_tables:
        flc_cols = {c['name'] for c in insp.get_columns('family_learning_comments')}
        if 'lesson_id' not in flc_cols:
            op.add_column(
                'family_learning_comments',
                sa.Column('lesson_id', sa.Integer(), sa.ForeignKey('Lessons.lesson_id', ondelete='SET NULL'), nullable=True),
            )

    indexes = [
        ('ix_balance_transactions_student_id', 'balance_transactions', 'student_id'),
        ('ix_balance_transactions_kind', 'balance_transactions', 'kind'),
        ('ix_balance_transactions_lesson_id', 'balance_transactions', 'lesson_id'),
        ('ix_balance_transactions_created_at', 'balance_transactions', 'created_at'),
        ('ix_lesson_reschedule_requests_lesson_id', 'lesson_reschedule_requests', 'lesson_id'),
        ('ix_lesson_reschedule_requests_student_id', 'lesson_reschedule_requests', 'student_id'),
        ('ix_lesson_reschedule_requests_status', 'lesson_reschedule_requests', 'status'),
        ('ix_lesson_reschedule_requests_created_at', 'lesson_reschedule_requests', 'created_at'),
        ('ix_family_learning_comments_lesson_id', 'family_learning_comments', 'lesson_id'),
    ]
    refreshed_tables = set(sa.inspect(bind).get_table_names())
    for idx_name, table_name, col_name in indexes:
        if table_name not in refreshed_tables:
            continue
        cols = {c['name'] for c in sa.inspect(bind).get_columns(table_name)}
        if col_name not in cols:
            continue
        op.execute(
            sa.text(
                f'CREATE INDEX IF NOT EXISTS {_quote_ident(idx_name)} '
                f'ON {_quote_ident(table_name)} ({_quote_ident(col_name)})'
            )
        )


def downgrade():
    # Expand-only safety: no destructive drops in automated downgrade.
    pass
