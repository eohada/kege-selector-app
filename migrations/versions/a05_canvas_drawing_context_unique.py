"""Enforce one canvas drawing per owner, task, and context.

Revision ID: a05_canvas_uq_20261203
Revises: 20261107_notify_course_schema
Create Date: 2026-12-03
"""

from alembic import op
import sqlalchemy as sa


revision = "a05_canvas_uq_20261203"
down_revision = "20261107_notify_course_schema"
branch_labels = None
depends_on = None


TABLE = "TaskCanvasDrawings"
NON_NULL_INDEX = "uq_canvas_user_task_context_id"
NULL_INDEX = "uq_canvas_user_task_context_null"


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if TABLE not in inspector.get_table_names():
        return

    bind = op.get_bind()
    duplicate_non_null = bind.execute(sa.text(
        'SELECT user_id, task_id, context_type, context_id '
        'FROM "TaskCanvasDrawings" WHERE context_id IS NOT NULL '
        'GROUP BY user_id, task_id, context_type, context_id '
        'HAVING COUNT(*) > 1 LIMIT 1'
    )).first()
    duplicate_null = bind.execute(sa.text(
        'SELECT user_id, task_id, context_type '
        'FROM "TaskCanvasDrawings" WHERE context_id IS NULL '
        'GROUP BY user_id, task_id, context_type '
        'HAVING COUNT(*) > 1 LIMIT 1'
    )).first()
    if duplicate_non_null or duplicate_null:
        raise RuntimeError(
            "TaskCanvasDrawings contains duplicate context rows; reconcile them without discarding strokes before applying R-A05."
        )

    existing = {index["name"] for index in inspector.get_indexes(TABLE)}
    if NON_NULL_INDEX not in existing:
        op.create_index(
            NON_NULL_INDEX,
            TABLE,
            ["user_id", "task_id", "context_type", "context_id"],
            unique=True,
            postgresql_where=sa.text("context_id IS NOT NULL"),
            sqlite_where=sa.text("context_id IS NOT NULL"),
        )
    if NULL_INDEX not in existing:
        op.create_index(
            NULL_INDEX,
            TABLE,
            ["user_id", "task_id", "context_type"],
            unique=True,
            postgresql_where=sa.text("context_id IS NULL"),
            sqlite_where=sa.text("context_id IS NULL"),
        )


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if TABLE not in inspector.get_table_names():
        return
    existing = {index["name"] for index in inspector.get_indexes(TABLE)}
    if NULL_INDEX in existing:
        op.drop_index(NULL_INDEX, table_name=TABLE)
    if NON_NULL_INDEX in existing:
        op.drop_index(NON_NULL_INDEX, table_name=TABLE)
