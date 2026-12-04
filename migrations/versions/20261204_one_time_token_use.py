"""Add durable replay protection for one-time signed security actions.

Revision ID: 20261204_one_time_token_use
Revises: 20261204_user_session_version
Create Date: 2026-12-04
"""

from alembic import op
import sqlalchemy as sa


revision = '20261204_one_time_token_use'
down_revision = '20261204_user_session_version'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if 'Users' not in tables:
        return

    if 'OneTimeSecurityTokenUses' not in tables:
        op.create_table(
            'OneTimeSecurityTokenUses',
            sa.Column('token_hash', sa.String(length=64), nullable=False),
            sa.Column('purpose', sa.String(length=40), nullable=False),
            sa.Column('actor_user_id', sa.Integer(), nullable=False),
            sa.Column('actor_role', sa.String(length=32), nullable=True),
            sa.Column('expires_at', sa.BigInteger(), nullable=False),
            sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(['actor_user_id'], ['Users.id'], ondelete='CASCADE'),
            sa.PrimaryKeyConstraint('token_hash'),
        )

    inspector = sa.inspect(op.get_bind())
    indexes = {index['name'] for index in inspector.get_indexes('OneTimeSecurityTokenUses')}
    for column in ('purpose', 'actor_user_id', 'expires_at'):
        name = f'ix_OneTimeSecurityTokenUses_{column}'
        if name not in indexes:
            op.create_index(name, 'OneTimeSecurityTokenUses', [column], unique=False)


def downgrade():
    # Expand-only: keep this table so older application code remains compatible.
    pass
