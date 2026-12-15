"""add explicit metadata for demo leads

Revision ID: demo_call_request_metadata
Revises: add_telegram_deliveries
"""
from alembic import op
import sqlalchemy as sa

revision = 'demo_call_request_metadata'
down_revision = 'add_telegram_child_preference'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = next((name for name in inspector.get_table_names() if name.lower() == 'callrequests'), None)
    if table_name is None:
        return

    columns = {column['name'].lower() for column in inspector.get_columns(table_name)}
    required_columns = (
        ('is_demo', sa.Boolean(), False, sa.false()),
        ('consent_given_at', sa.DateTime(timezone=True), True, None),
        ('source', sa.String(length=50), True, None),
    )
    for column_name, column_type, nullable, server_default in required_columns:
        if column_name not in columns:
            op.add_column(
                table_name,
                sa.Column(column_name, column_type, nullable=nullable, server_default=server_default),
            )

    inspector = sa.inspect(bind)
    existing_indexes = {index['name'].lower() for index in inspector.get_indexes(table_name) if index.get('name')}
    for index_name, column_name in (
        ('ix_CallRequests_is_demo', 'is_demo'),
        ('ix_CallRequests_source', 'source'),
    ):
        if index_name.lower() not in existing_indexes:
            op.create_index(index_name, table_name, [column_name])


def downgrade():
    op.drop_index('ix_CallRequests_source', table_name='CallRequests')
    op.drop_index('ix_CallRequests_is_demo', table_name='CallRequests')
    op.drop_column('CallRequests', 'source')
    op.drop_column('CallRequests', 'consent_given_at')
    op.drop_column('CallRequests', 'is_demo')
