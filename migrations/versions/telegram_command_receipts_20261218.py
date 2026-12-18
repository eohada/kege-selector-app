"""Add durable receipts for Telegram workspace commands.

Revision ID: telegram_commands_20261218
Revises: time_engine_recurring_fold_20261126
"""
from alembic import op
import sqlalchemy as sa

revision = 'telegram_commands_20261218'
down_revision = 'time_engine_recurring_fold_20261126'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'telegram_command_receipts',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('key', sa.String(80), nullable=False),
        sa.Column('fingerprint', sa.String(64), nullable=False),
        sa.Column('action', sa.String(48), nullable=False),
        sa.Column('result', sa.JSON(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('user_id', 'key', name='uq_telegram_command_user_key'),
    )


def downgrade():
    op.drop_table('telegram_command_receipts')
