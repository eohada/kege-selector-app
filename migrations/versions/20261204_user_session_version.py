"""Add session revocation, forced-password-change, and Telegram challenge fields.

Revision ID: 20261204_user_session_version
Revises: a05_canvas_uq_20261203
Create Date: 2026-12-04
"""

from alembic import op
import sqlalchemy as sa


revision = '20261204_user_session_version'
down_revision = 'a05_canvas_uq_20261203'
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if 'Users' not in inspector.get_table_names():
        return
    columns = {column['name'] for column in inspector.get_columns('Users')}
    if 'session_version' not in columns:
        op.add_column(
            'Users',
            sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'),
        )
    if 'must_change_password' not in columns:
        op.add_column(
            'Users',
            sa.Column('must_change_password', sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    lead_table = 'TelegramStartLeads'
    if lead_table in inspector.get_table_names():
        lead_columns = {column['name'] for column in inspector.get_columns(lead_table)}
        for name, column in (
            ('link_challenge_hash', sa.Column('link_challenge_hash', sa.String(length=64), nullable=True)),
            ('link_target_user_id', sa.Column('link_target_user_id', sa.Integer(), nullable=True)),
            ('link_challenge_expires_at', sa.Column('link_challenge_expires_at', sa.BigInteger(), nullable=True)),
        ):
            if name not in lead_columns:
                op.add_column(lead_table, column)


def downgrade():
    # Expand-only: keep this column so application rollback remains compatible.
    pass
