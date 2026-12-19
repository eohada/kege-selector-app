"""Mark explicitly published support replies. Existing notes remain private."""
from alembic import op
import sqlalchemy as sa

revision = 'telegram_public_support_20261222'
down_revision = 'family_comments_20261220'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('PlatformSupportComments', sa.Column(
        'is_public', sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column('PlatformSupportComments', 'is_public')
