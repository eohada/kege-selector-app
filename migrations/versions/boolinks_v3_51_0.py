"""Expand-only migration: entity_links table for BooLinks & backlinks (v3.51.0).

Revision ID: boolinks_v3_51_0
Revises: note_items_v3_50_3
Create Date: 2027-01-02
"""
from alembic import op
import sqlalchemy as sa

revision = 'boolinks_v3_51_0'
down_revision = 'note_items_v3_50_3'
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    if 'entity_links' not in insp.get_table_names():
        op.create_table(
            'entity_links',
            sa.Column('id', sa.Integer(), primary_key=True),
            sa.Column('source_type', sa.String(40), nullable=False),
            sa.Column('source_id', sa.String(64), nullable=False),
            sa.Column('source_title', sa.String(255), nullable=False, server_default=''),
            sa.Column('source_url', sa.String(500), nullable=False, server_default=''),
            sa.Column('target_type', sa.String(40), nullable=False),
            sa.Column('target_id', sa.String(128), nullable=False),
            sa.Column('target_label', sa.String(255), nullable=False, server_default=''),
            sa.Column('created_by_user_id', sa.Integer(), sa.ForeignKey('Users.id', ondelete='CASCADE'), nullable=False),
            sa.Column('visibility', sa.String(24), nullable=False, server_default='private_teacher'),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
            sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        )

    if dialect == 'postgresql':
        with op.get_context().autocommit_block():
            op.execute(sa.text(
                'CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_entity_links_source '
                'ON entity_links (source_type, source_id)'
            ))
            op.execute(sa.text(
                'CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_entity_links_target '
                'ON entity_links (target_type, target_id)'
            ))
            op.execute(sa.text(
                'CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_entity_links_created_by '
                'ON entity_links (created_by_user_id)'
            ))
    else:
        existing_idx = {idx.get('name') for idx in sa.inspect(bind).get_indexes('entity_links')}
        if 'ix_entity_links_source' not in existing_idx:
            op.create_index('ix_entity_links_source', 'entity_links', ['source_type', 'source_id'])
        if 'ix_entity_links_target' not in existing_idx:
            op.create_index('ix_entity_links_target', 'entity_links', ['target_type', 'target_id'])
        if 'ix_entity_links_created_by' not in existing_idx:
            op.create_index('ix_entity_links_created_by', 'entity_links', ['created_by_user_id'])


def downgrade():
    pass
