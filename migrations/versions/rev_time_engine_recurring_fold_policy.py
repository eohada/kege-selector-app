"""Persist which occurrence of a repeated local wall time a lesson series uses.

Existing series retain the previous earlier-occurrence behavior.
"""
from alembic import op
import sqlalchemy as sa


revision = 'time_engine_recurring_fold_20261126'
down_revision = 'timespace_reminders_20261125'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = {name.lower(): name for name in inspector.get_table_names()}
    table_name = tables.get('recurringlessonslots')
    if not table_name:
        return
    columns = {column['name'].lower() for column in inspector.get_columns(table_name)}
    if 'fold_policy' not in columns:
        op.add_column(
            table_name,
            sa.Column('fold_policy', sa.String(length=8), nullable=False, server_default='earlier'),
        )


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = {name.lower(): name for name in inspector.get_table_names()}
    table_name = tables.get('recurringlessonslots')
    if not table_name:
        return
    columns = {column['name'].lower() for column in inspector.get_columns(table_name)}
    if 'fold_policy' in columns:
        op.drop_column(table_name, 'fold_policy')
