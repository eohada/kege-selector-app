"""Compare the Sandbox candidate with the upstream migrations in a test cluster."""

import importlib.util
import os
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL


def test_engine(database: str):
    host = os.environ.get("PGHOST", "")
    if not host.startswith("/tmp/oristera-sandbox-outbox.") or not host.endswith("/socket"):
        raise RuntimeError("An isolated test socket is required")
    if os.environ.get("PGUSER") != "sandbox_migrator" or os.environ.get("PGDATABASE") != "boostudy_sandbox":
        raise RuntimeError("The isolated test role and database are required")
    return create_engine(URL.create(
        "postgresql+psycopg2", username="sandbox_migrator", database=database,
        query={"host": host},
    ))


def schema_contract(connection):
    inspector = inspect(connection)
    table = "TelegramDeliveries"
    columns = [
        (column["name"], str(column["type"]), column["nullable"], column["default"])
        for column in inspector.get_columns(table)
    ]
    foreign_keys = sorted(
        (tuple(key["constrained_columns"]), key["referred_table"], tuple(key["referred_columns"]),
         tuple(sorted(key["options"].items())))
        for key in inspector.get_foreign_keys(table)
    )
    indexes = {
        (tuple(index["column_names"]), bool(index["unique"]))
        for index in inspector.get_indexes(table) if not index.get("duplicates_constraint")
    }
    unique = sorted(tuple(item["column_names"]) for item in inspector.get_unique_constraints(table))
    primary = tuple(inspector.get_pk_constraint(table)["constrained_columns"])
    return columns, foreign_keys, indexes, unique, primary


def main():
    root = Path(__file__).resolve().parents[2]
    candidate = test_engine("boostudy_sandbox")
    reference = test_engine("oristera_outbox_reference")
    migrations = (
        "20261003_add_telegram_deliveries.py",
        "20261004_telegram_delivery_indexes.py",
        "20261004_telegram_delivery_contract_indexes.py",
    )
    try:
        with reference.begin() as connection:
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                for filename in migrations:
                    spec = importlib.util.spec_from_file_location("upstream_migration", root / "migrations/versions" / filename)
                    module = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(module)
                    module.upgrade()
        with candidate.connect() as left, reference.connect() as right:
            if schema_contract(left) != schema_contract(right):
                raise RuntimeError("Sandbox outbox differs from the upstream migration contract")
    finally:
        candidate.dispose()
        reference.dispose()
    print("Sandbox outbox matches upstream columns, keys and index coverage")


if __name__ == "__main__":
    main()
