"""add mapped indexes for Telegram delivery outbox

Revision ID: telegram_delivery_indexes
Revises: add_telegram_child_preference
"""
from alembic import op
import sqlalchemy as sa


revision = 'telegram_delivery_indexes'
down_revision = 'add_telegram_child_preference'
branch_labels = None
depends_on = None


def upgrade():
    """Add the per-column indexes declared by TelegramDelivery's model."""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = next((name for name in inspector.get_table_names() if name.lower() == 'telegramdeliveries'), None)
    if table_name is None:
        return
    existing_indexes = {index['name'].lower() for index in inspector.get_indexes(table_name) if index.get('name')}
    for name, column in (
        ('ix_TelegramDeliveries_telegram_chat_id', 'telegram_chat_id'),
        ('ix_TelegramDeliveries_kind', 'kind'),
        ('ix_TelegramDeliveries_priority', 'priority'),
        ('ix_TelegramDeliveries_status', 'status'),
        ('ix_TelegramDeliveries_next_attempt_at', 'next_attempt_at'),
        ('ix_TelegramDeliveries_created_at', 'created_at'),
        ('ix_TelegramDeliveries_processing_started_at', 'processing_started_at'),
    ):
        if name.lower() not in existing_indexes:
            op.create_index(name, table_name, [column])


def downgrade():
    for name in (
        'ix_TelegramDeliveries_processing_started_at',
        'ix_TelegramDeliveries_created_at',
        'ix_TelegramDeliveries_next_attempt_at',
        'ix_TelegramDeliveries_status',
        'ix_TelegramDeliveries_priority',
        'ix_TelegramDeliveries_kind',
        'ix_TelegramDeliveries_telegram_chat_id',
    ):
        op.drop_index(name, table_name='TelegramDeliveries')
