"""Bind Code Judge suites to versioned AI Lab assignments.

Revision ID: ai_lab_cj_assignment
Revises: ai_lab_code_judge_rubric
Create Date: 2026-10-16
"""

from alembic import op
import sqlalchemy as sa


revision = "ai_lab_cj_assignment"
down_revision = "ai_lab_code_judge_rubric"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = next((name for name in inspector.get_table_names() if name.lower() == "ailabcodejudgetestsets"), None)
    if table_name is None:
        return

    columns = {column["name"].lower() for column in inspector.get_columns(table_name)}
    if "assignment_id" not in columns:
        op.add_column(table_name, sa.Column("assignment_id", sa.String(length=120), nullable=True))
    if "assignment_version" not in columns:
        op.add_column(table_name, sa.Column("assignment_version", sa.Integer(), nullable=True))
    if "rubric_version" not in columns:
        op.add_column(
            table_name,
            sa.Column("rubric_version", sa.Integer(), nullable=False, server_default="1"),
        )
    else:
        op.execute(sa.text(f'UPDATE "{table_name}" SET rubric_version = 1 WHERE rubric_version IS NULL'))
        op.alter_column(
            table_name,
            "rubric_version",
            existing_type=sa.Integer(),
            nullable=False,
            server_default="1",
        )

    indexes = {index["name"].lower() for index in sa.inspect(bind).get_indexes(table_name) if index.get("name")}
    if "ix_ailabcodejudgetestsets_assignment_id" not in indexes:
        op.create_index("ix_AiLabCodeJudgeTestSets_assignment_id", table_name, ["assignment_id"])


def downgrade():
    with op.batch_alter_table("AiLabCodeJudgeTestSets") as batch:
        batch.drop_index("ix_AiLabCodeJudgeTestSets_assignment_id")
        batch.drop_column("rubric_version")
        batch.drop_column("assignment_version")
        batch.drop_column("assignment_id")
