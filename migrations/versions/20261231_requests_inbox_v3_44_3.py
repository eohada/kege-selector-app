"""Requests inbox v3.44.3: add nullable teacher_response, resolved_by_user_id, resolved_at to CallRequests (expand-only)

Revision ID: requests_inbox_v3_44_3
Revises: parent_cabinet_v3_44_0
Create Date: 2026-12-31
"""
from alembic import op
import sqlalchemy as sa


revision = 'requests_inbox_v3_44_3'
down_revision = 'parent_cabinet_v3_44_0'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing_tables = set(insp.get_table_names())

    if 'CallRequests' in existing_tables:
        cols = {c['name'] for c in insp.get_columns('CallRequests')}
        if 'teacher_response' not in cols:
            op.add_column('CallRequests', sa.Column('teacher_response', sa.Text(), nullable=True))
        if 'resolved_by_user_id' not in cols:
            op.add_column(
                'CallRequests',
                sa.Column(
                    'resolved_by_user_id',
                    sa.Integer(),
                    sa.ForeignKey('Users.id', ondelete='SET NULL'),
                    nullable=True,
                ),
            )
        if 'resolved_at' not in cols:
            op.add_column(
                'CallRequests',
                sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
            )


def downgrade():
    # Expand-only safety: no destructive drops in automated downgrade.
    pass
