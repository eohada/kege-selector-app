"""Expand platform support reports with ownership and private notes.

Revision ID: 20261205_admin_support_core
Revises: 20261204_one_time_token_use
Create Date: 2026-12-05
"""

from alembic import op
import sqlalchemy as sa


revision = '20261205_admin_support_core'
down_revision = '20261204_one_time_token_use'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if 'PlatformBugReports' not in tables or 'Users' not in tables:
        raise RuntimeError('PlatformBugReports and Users must exist before the support-core expansion')

    columns = {column['name'] for column in inspector.get_columns('PlatformBugReports')}
    with op.batch_alter_table('PlatformBugReports') as batch:
        if 'category' not in columns:
            batch.add_column(sa.Column('category', sa.String(length=40), nullable=False, server_default='general'))
        if 'priority' not in columns:
            batch.add_column(sa.Column('priority', sa.String(length=20), nullable=False, server_default='normal'))
        if 'assignee_id' not in columns:
            batch.add_column(sa.Column('assignee_id', sa.Integer(), nullable=True))
            batch.create_foreign_key(
                'fk_PlatformBugReports_assignee_Users',
                'Users',
                ['assignee_id'],
                ['id'],
                ondelete='SET NULL',
            )

    inspector = sa.inspect(bind)
    indexes = {index['name'] for index in inspector.get_indexes('PlatformBugReports')}
    for column in ('category', 'priority', 'assignee_id'):
        index_name = f'ix_PlatformBugReports_{column}'
        if index_name not in indexes:
            op.create_index(index_name, 'PlatformBugReports', [column], unique=False)

    if 'PlatformSupportComments' not in set(sa.inspect(bind).get_table_names()):
        op.create_table(
            'PlatformSupportComments',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('report_id', sa.Integer(), nullable=False),
            sa.Column('author_user_id', sa.Integer(), nullable=True),
            sa.Column('author_label', sa.String(length=100), nullable=True),
            sa.Column('body', sa.Text(), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.ForeignKeyConstraint(['report_id'], ['PlatformBugReports.id'], ondelete='CASCADE'),
            sa.ForeignKeyConstraint(['author_user_id'], ['Users.id'], ondelete='SET NULL'),
        )
        op.create_index(
            'ix_PlatformSupportComments_report_created',
            'PlatformSupportComments',
            ['report_id', 'created_at'],
            unique=False,
        )


def downgrade():
    # Expand-only: keep support data and additive columns for older application slots.
    pass
