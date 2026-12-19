"""Add explicitly published family learning comments.

Revision ID: family_comments_20261220
Revises: telegram_roles_20261219
"""
from alembic import op
import sqlalchemy as sa

revision = 'family_comments_20261220'
down_revision = 'telegram_roles_20261219'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('family_learning_comments',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('student_id', sa.Integer(), sa.ForeignKey('Students.student_id', ondelete='CASCADE'), nullable=False),
        sa.Column('author_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
        sa.Column('request_key', sa.String(80), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('revoked_at', sa.DateTime(timezone=True)),
        sa.UniqueConstraint('author_id', 'request_key', name='uq_family_learning_comment_request'))
    op.create_index('ix_family_learning_comments_student_id', 'family_learning_comments', ['student_id'])


def downgrade():
    op.drop_index('ix_family_learning_comments_student_id', table_name='family_learning_comments')
    op.drop_table('family_learning_comments')
