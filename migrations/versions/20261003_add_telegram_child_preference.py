"""add parent Telegram selected-child preference

Revision ID: add_telegram_child_preference
Revises: add_telegram_deliveries
"""
from alembic import op
import sqlalchemy as sa

revision = 'add_telegram_child_preference'
down_revision = 'add_telegram_deliveries'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = next((name for name in inspector.get_table_names() if name.lower() == 'userprofiles'), None)
    if table_name is None:
        return

    columns = {column['name'].lower() for column in inspector.get_columns(table_name)}
    column_name = 'telegram_selected_child_id'
    if column_name not in columns:
        op.add_column(table_name, sa.Column(column_name, sa.Integer(), nullable=True))

    inspector = sa.inspect(bind)
    foreign_key_exists = any(
        [column.lower() for column in foreign_key.get('constrained_columns') or []] == [column_name]
        and (foreign_key.get('referred_table') or '').lower() == 'students'
        for foreign_key in inspector.get_foreign_keys(table_name)
    )
    if not foreign_key_exists:
        op.create_foreign_key(
            'fk_user_profiles_telegram_selected_child', table_name, 'Students',
            [column_name], ['student_id'], ondelete='SET NULL',
        )

    existing_indexes = {index['name'].lower() for index in inspector.get_indexes(table_name) if index.get('name')}
    if 'ix_userprofiles_telegram_selected_child_id' not in existing_indexes:
        op.create_index('ix_UserProfiles_telegram_selected_child_id', table_name, [column_name])


def downgrade():
    op.drop_index('ix_UserProfiles_telegram_selected_child_id', table_name='UserProfiles')
    op.drop_constraint('fk_user_profiles_telegram_selected_child', 'UserProfiles', type_='foreignkey')
    op.drop_column('UserProfiles', 'telegram_selected_child_id')
