"""Persist the last selected Telegram role.

Revision ID: telegram_roles_20261219
Revises: telegram_digests_20261218
"""
from alembic import op
import sqlalchemy as sa

revision = 'telegram_roles_20261219'
down_revision = 'telegram_digests_20261218'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('telegram_role_preferences',
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'),
                  primary_key=True, autoincrement=False),
        sa.Column('role', sa.String(20), nullable=False),
        sa.CheckConstraint("role IN ('teacher','tutor','student','parent','admin','creator')",
                           name='ck_telegram_role_preference'))


def downgrade():
    op.drop_table('telegram_role_preferences')
