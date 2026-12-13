"""Add criterion definitions to local Code Judge test sets.

Revision ID: ai_lab_code_judge_rubric
Revises: ai_lab_code_judge
Create Date: 2026-10-16
"""

from alembic import op
import sqlalchemy as sa


revision = "ai_lab_code_judge_rubric"
down_revision = "ai_lab_code_judge"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    table_name = next((name for name in inspector.get_table_names() if name.lower() == "ailabcodejudgetestsets"), None)
    if table_name is None:
        return
    columns = {column["name"].lower() for column in inspector.get_columns(table_name)}
    if "rubric_json" not in columns:
        op.add_column(
            table_name,
            sa.Column("rubric_json", sa.JSON(), nullable=False, server_default="[]"),
        )
    else:
        op.execute(sa.text(f'UPDATE "{table_name}" SET rubric_json = \'[]\' WHERE rubric_json IS NULL'))
        op.alter_column(
            table_name,
            "rubric_json",
            existing_type=sa.JSON(),
            nullable=False,
            server_default="[]",
        )


def downgrade():
    with op.batch_alter_table("AiLabCodeJudgeTestSets") as batch:
        batch.drop_column("rubric_json")
