"""Store opt-in Telegram digest schedules.

Revision ID: telegram_digests_20261218
Revises: telegram_commands_20261218
"""
from alembic import op
import sqlalchemy as sa

revision = 'telegram_digests_20261218'
down_revision = 'telegram_commands_20261218'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('telegram_digest_preferences',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('role', sa.String(20), nullable=False),
        sa.Column('period', sa.String(12), nullable=False),
        sa.Column('wall_time', sa.String(5), nullable=False),
        sa.Column('weekday', sa.Integer(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False),
        sa.UniqueConstraint('user_id', 'role', 'period', name='uq_telegram_digest_role_period'))
    op.create_index('ix_telegram_digest_preferences_user_id', 'telegram_digest_preferences', ['user_id'])


def downgrade():
    op.drop_index('ix_telegram_digest_preferences_user_id', table_name='telegram_digest_preferences')
    op.drop_table('telegram_digest_preferences')
