"""complete Telegram delivery outbox index contract

Revision ID: tg_delivery_contract_idx
Revises: telegram_delivery_indexes
"""
from alembic import op
import sqlalchemy as sa


revision = 'tg_delivery_contract_idx'
down_revision = 'telegram_delivery_indexes'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = next((name for name in inspector.get_table_names() if name.lower() == 'telegramdeliveries'), None)
    if table_name is None:
        return
    existing_indexes = {index['name'].lower() for index in inspector.get_indexes(table_name) if index.get('name')}
    for name, columns in (
        ('ix_TelegramDeliveries_notification_id', ['notification_id']),
        ('ix_TelegramDeliveries_user_id', ['user_id']),
        ('ix_telegram_delivery_due', ['status', 'next_attempt_at']),
        ('ix_telegram_delivery_recovery', ['status', 'processing_started_at']),
    ):
        if name.lower() not in existing_indexes:
            op.create_index(name, table_name, columns)


def downgrade():
    for name in (
        'ix_telegram_delivery_recovery',
        'ix_telegram_delivery_due',
        'ix_TelegramDeliveries_user_id',
        'ix_TelegramDeliveries_notification_id',
    ):
        op.drop_index(name, table_name='TelegramDeliveries')
