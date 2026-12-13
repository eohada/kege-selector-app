"""add durable Telegram delivery outbox

Revision ID: add_telegram_deliveries
Revises: rev_submission_ai_reviews
"""
from alembic import op
import sqlalchemy as sa

revision = 'add_telegram_deliveries'
down_revision = 'rev_submission_ai_reviews'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    table_name = 'TelegramDeliveries'
    existing_tables = {name.lower() for name in sa.inspect(bind).get_table_names()}
    if table_name.lower() not in existing_tables:
        op.create_table(
            table_name,
            sa.Column('delivery_id', sa.Integer(), primary_key=True),
            sa.Column('user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('notification_id', sa.Integer(), sa.ForeignKey('UserNotifications.notification_id', ondelete='SET NULL'), nullable=True),
            sa.Column('telegram_chat_id', sa.BigInteger(), nullable=True),
            sa.Column('kind', sa.String(length=50), nullable=False, server_default='generic'),
            sa.Column('payload', sa.JSON(), nullable=False),
            sa.Column('priority', sa.String(length=20), nullable=False, server_default='normal'),
            sa.Column('dedupe_key', sa.String(length=255), nullable=False),
            sa.Column('status', sa.String(length=20), nullable=False, server_default='pending'),
            sa.Column('attempt_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column('processing_started_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('last_attempt_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
            sa.Column('last_error', sa.Text(), nullable=True),
            sa.UniqueConstraint('dedupe_key', name='uq_telegram_delivery_dedupe'),
        )

    requested_indexes = (
        ('ix_telegram_deliveries_user_id', ['user_id']),
        ('ix_telegram_deliveries_notification_id', ['notification_id']),
        ('ix_telegram_deliveries_due', ['status', 'next_attempt_at']),
        ('ix_telegram_deliveries_recovery', ['status', 'processing_started_at']),
    )
    for index_name, columns in requested_indexes:
        current_indexes = {
            index['name'].lower()
            for index in sa.inspect(bind).get_indexes(table_name)
            if index.get('name')
        }
        if index_name.lower() not in current_indexes:
            op.create_index(index_name, table_name, columns)


def downgrade():
    op.drop_index('ix_telegram_deliveries_recovery', table_name='TelegramDeliveries')
    op.drop_index('ix_telegram_deliveries_due', table_name='TelegramDeliveries')
    op.drop_index('ix_telegram_deliveries_notification_id', table_name='TelegramDeliveries')
    op.drop_index('ix_telegram_deliveries_user_id', table_name='TelegramDeliveries')
    op.drop_table('TelegramDeliveries')
