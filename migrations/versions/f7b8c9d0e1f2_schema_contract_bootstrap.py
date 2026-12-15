"""Bring pre-Alembic production databases up to the mapped schema contract.

Revision ID: f7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-08-10 16:25:00.000000
"""
from alembic import op
import sqlalchemy as sa
import os


revision = "f7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def _actual_name(table_names, expected_name):
    expected = expected_name.lower()
    return next((name for name in table_names if name.lower() == expected), None)


def _runtime_role(bind):
    if bind.dialect.name != "postgresql":
        return None

    database_name = bind.execute(sa.text("SELECT current_database()")).scalar_one()
    role_name = os.environ.get("BOOSTUDY_RUNTIME_DB_ROLE") or f"{database_name}_runtime"
    exists = bind.execute(
        sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"),
        {"role_name": role_name},
    ).first()
    if exists:
        return role_name

    if os.environ.get("BOOSTUDY_RUNTIME_DB_ROLE") or database_name in {
        "boostudy_admin",
        "boostudy_sandbox",
    }:
        raise RuntimeError(
            f"Required runtime database role {role_name!r} does not exist for {database_name!r}"
        )
    return None


def _grant_runtime_access(bind, runtime_role, tables):
    if not runtime_role:
        return

    preparer = bind.dialect.identifier_preparer
    quoted_role = preparer.quote(runtime_role)
    for table in tables:
        qualified_table = preparer.format_table(table)
        bind.exec_driver_sql(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE {qualified_table} TO {quoted_role}"
        )

        sequence_names = bind.execute(
            sa.text(
                """
                SELECT sequence_namespace.nspname, sequence_class.relname
                FROM pg_class AS sequence_class
                JOIN pg_namespace AS sequence_namespace
                  ON sequence_namespace.oid = sequence_class.relnamespace
                JOIN pg_depend AS dependency
                  ON dependency.objid = sequence_class.oid
                WHERE sequence_class.relkind = 'S'
                  AND dependency.classid = 'pg_class'::regclass
                  AND dependency.refclassid = 'pg_class'::regclass
                  AND dependency.deptype IN ('a', 'i')
                  AND dependency.refobjid = to_regclass(:table_name)
                """
            ),
            {"table_name": qualified_table},
        ).all()
        for sequence_schema, sequence_name in sequence_names:
            qualified_sequence = (
                f"{preparer.quote_schema(sequence_schema)}.{preparer.quote(sequence_name)}"
            )
            bind.exec_driver_sql(
                f"GRANT USAGE, SELECT ON SEQUENCE {qualified_sequence} TO {quoted_role}"
            )

    if sa.inspect(bind).has_table("alembic_version", schema="public"):
        bind.exec_driver_sql(
            f"GRANT SELECT ON TABLE {preparer.quote_schema('public')}."
            f"{preparer.quote('alembic_version')} TO {quoted_role}"
        )


def upgrade():
    """Expand missing mapped structures without changing or deleting data.

    Older BooStudy installations used ``create_all`` and manual SQL before
    Alembic. Some were stamped at a later revision despite missing structures.
    This migration reconciles those installations with the mapped metadata.
    New columns are deliberately nullable: existing rows remain valid and
    application defaults populate values written after the migration.
    """
    from app.models import db

    bind = op.get_bind()
    metadata = db.metadata
    inspector = sa.inspect(bind)
    existing_names = set(inspector.get_table_names())
    runtime_role = _runtime_role(bind)

    missing_tables = [
        table
        for table_name, table in metadata.tables.items()
        if _actual_name(existing_names, table_name) is None
    ]
    if missing_tables:
        metadata.create_all(bind=bind, tables=missing_tables, checkfirst=True)
        _grant_runtime_access(bind, runtime_role, missing_tables)
    elif runtime_role:
        _grant_runtime_access(bind, runtime_role, ())

    inspector = sa.inspect(bind)
    actual_tables = set(inspector.get_table_names())
    for expected_name, table in metadata.tables.items():
        table_name = _actual_name(actual_tables, expected_name)
        if table_name is None:
            continue

        existing_columns = {
            column["name"].lower() for column in inspector.get_columns(table_name)
        }
        for column in table.columns:
            if column.name.lower() in existing_columns or column.primary_key:
                continue
            op.add_column(
                table_name,
                sa.Column(
                    column.name,
                    column.type,
                    nullable=True,
                    server_default=column.server_default,
                ),
            )

    inspector = sa.inspect(bind)
    actual_tables = set(inspector.get_table_names())
    for expected_name, table in metadata.tables.items():
        table_name = _actual_name(actual_tables, expected_name)
        if table_name is None:
            continue
        existing_indexes = {
            index["name"].lower()
            for index in inspector.get_indexes(table_name)
            if index.get("name")
        }
        for index in table.indexes:
            if index.name and index.name.lower() not in existing_indexes:
                index.create(bind=bind)


def downgrade():
    # Expand-only production migration: structures are intentionally retained.
    pass
