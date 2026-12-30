"""Idempotent, zero-destructive schema migration helper for QA Platform v3.33.0.

Strictly additive ONLY on QA tables (test_cases, bug_reports, qa_test_runs, qa_test_run_results):
NO DROP, NO RENAME, NO DELETE, NO NOT NULL without DEFAULT.
Safe to call repeatedly on both PostgreSQL and SQLite.
"""
from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Optional

from flask import has_app_context

logger = logging.getLogger(__name__)

_ROOT_DIR = Path(__file__).resolve().parents[2]
_GIT_SHA_CACHE: Optional[str] = None
_SCHEMA_ENSURED = False


def get_git_sha() -> str:
    """Return short git SHA from env (preferred in container) or local git."""
    global _GIT_SHA_CACHE
    for env_key in ("GIT_SHA", "APP_GIT_SHA", "BOOSTUDY_GIT_SHA", "COMMIT_SHA"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val[:12]
    if _GIT_SHA_CACHE is not None:
        return _GIT_SHA_CACHE
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short=8", "HEAD"],
            cwd=str(_ROOT_DIR),
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        _GIT_SHA_CACHE = out.decode("utf-8").strip()[:12]
    except Exception:
        _GIT_SHA_CACHE = "unknown"
    return _GIT_SHA_CACHE


def ensure_qa_v333_schema(*, force: bool = False) -> bool:
    """Apply additive v3.33.0 QA schema updates idempotently."""
    global _SCHEMA_ENSURED
    if _SCHEMA_ENSURED and not force:
        return True
    if not has_app_context():
        return False

    from core.db_models import db

    try:
        dialect = db.engine.dialect.name
        with db.engine.begin() as conn:
            if dialect == "postgresql":
                # Avoid noisy "must be owner of table" DDL errors when runtime user lacks ALTER rights
                existing_cols = {
                    (r[0], r[1])
                    for r in conn.exec_driver_sql(
                        "SELECT table_name, column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name IN ('test_cases', 'test_steps', 'bug_reports', 'qa_test_run_results')"
                    ).fetchall()
                }
                existing_tables = {
                    r[0]
                    for r in conn.exec_driver_sql(
                        "SELECT table_name FROM information_schema.tables "
                        "WHERE table_schema = 'public' AND table_name IN ('qa_test_runs', 'qa_test_run_results')"
                    ).fetchall()
                }
                col_checks = [
                    ("test_cases", "priority", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS priority VARCHAR(8) DEFAULT 'P2'"),
                    ("test_cases", "target_url", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS target_url VARCHAR(500)"),
                    ("test_cases", "required_role", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS required_role VARCHAR(32)"),
                    ("test_cases", "code", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS code VARCHAR(64)"),
                    ("test_cases", "sandbox_profile", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS sandbox_profile VARCHAR(64)"),
                    ("test_cases", "sandbox_preset", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS sandbox_preset VARCHAR(64)"),
                    ("test_cases", "start_url", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS start_url VARCHAR(500)"),
                    ("test_cases", "preconditions", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS preconditions TEXT"),
                    ("test_cases", "how_to_mark", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS how_to_mark TEXT"),
                    ("test_cases", "affected_areas_json", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS affected_areas_json TEXT"),
                    ("test_cases", "is_archived", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS is_archived BOOLEAN DEFAULT FALSE"),
                    ("test_cases", "source_file", "ALTER TABLE test_cases ADD COLUMN IF NOT EXISTS source_file VARCHAR(255)"),
                    ("test_steps", "watch_for", "ALTER TABLE test_steps ADD COLUMN IF NOT EXISTS watch_for TEXT"),
                    ("bug_reports", "module", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS module VARCHAR(100)"),
                    ("bug_reports", "blackbox_json", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS blackbox_json TEXT"),
                    ("bug_reports", "screenshot_data", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS screenshot_data TEXT"),
                    ("bug_reports", "viewport", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS viewport VARCHAR(32)"),
                    ("bug_reports", "app_version", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS app_version VARCHAR(32)"),
                    ("bug_reports", "git_sha", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS git_sha VARCHAR(40)"),
                    ("bug_reports", "actor_role", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS actor_role VARCHAR(64)"),
                    ("bug_reports", "fix_version", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS fix_version VARCHAR(64)"),
                    ("bug_reports", "fix_commit", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS fix_commit VARCHAR(64)"),
                    ("bug_reports", "fix_note", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS fix_note TEXT"),
                    ("bug_reports", "step_index", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS step_index INTEGER"),
                    ("bug_reports", "test_run_id", "ALTER TABLE bug_reports ADD COLUMN IF NOT EXISTS test_run_id INTEGER"),
                ]
                pg_statements = tuple(
                    stmt for tbl, col, stmt in col_checks if (tbl, col) not in existing_cols
                )
                if pg_statements and ("test_cases", "code") not in existing_cols:
                    pg_statements = pg_statements + ("CREATE INDEX IF NOT EXISTS ix_test_cases_code ON test_cases(code)",)
                if "qa_test_runs" not in existing_tables:
                    pg_statements = pg_statements + ("""
                    CREATE TABLE IF NOT EXISTS qa_test_runs (
                        id SERIAL PRIMARY KEY,
                        title VARCHAR(240) NOT NULL,
                        app_version VARCHAR(32) NOT NULL DEFAULT '',
                        git_sha VARCHAR(40),
                        scope VARCHAR(64) NOT NULL DEFAULT 'all',
                        modules_json TEXT,
                        status VARCHAR(32) NOT NULL DEFAULT 'in_progress',
                        created_by_id INTEGER REFERENCES "Users"(id) ON DELETE SET NULL,
                        created_at TIMESTAMP DEFAULT NOW(),
                        updated_at TIMESTAMP DEFAULT NOW()
                    )
                    """,)
                if "qa_test_run_results" not in existing_tables:
                    pg_statements = pg_statements + ("""
                    CREATE TABLE IF NOT EXISTS qa_test_run_results (
                        id SERIAL PRIMARY KEY,
                        test_run_id INTEGER NOT NULL REFERENCES qa_test_runs(id) ON DELETE CASCADE,
                        test_case_id INTEGER NOT NULL REFERENCES test_cases(id) ON DELETE CASCADE,
                        verdict VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                        checked_steps_json TEXT,
                        notes TEXT,
                        reason TEXT,
                        evidence_screenshot TEXT,
                        bug_report_id INTEGER,
                        tested_by_id INTEGER REFERENCES "Users"(id) ON DELETE SET NULL,
                        duration_sec INTEGER NOT NULL DEFAULT 0,
                        updated_at TIMESTAMP DEFAULT NOW()
                    )
                    """,)
                else:
                    for col, stmt in (
                        ("reason", "ALTER TABLE qa_test_run_results ADD COLUMN IF NOT EXISTS reason TEXT"),
                        ("evidence_screenshot", "ALTER TABLE qa_test_run_results ADD COLUMN IF NOT EXISTS evidence_screenshot TEXT"),
                        ("step_index", "ALTER TABLE qa_test_run_results ADD COLUMN IF NOT EXISTS step_index INTEGER"),
                        ("step_label", "ALTER TABLE qa_test_run_results ADD COLUMN IF NOT EXISTS step_label VARCHAR(255)"),
                    ):
                        if ("qa_test_run_results", col) not in existing_cols:
                            pg_statements = pg_statements + (stmt,)
                if pg_statements:
                    pg_statements = pg_statements + (
                        "CREATE INDEX IF NOT EXISTS ix_qa_test_run_results_run_id ON qa_test_run_results(test_run_id)",
                        "CREATE INDEX IF NOT EXISTS ix_qa_test_run_results_tc_id ON qa_test_run_results(test_case_id)",
                        "CREATE INDEX IF NOT EXISTS ix_bug_reports_test_run_id ON bug_reports(test_run_id)",
                    )
                for stmt in pg_statements:
                    conn.exec_driver_sql(stmt)
            else:
                # SQLite safe idempotent DDL
                sqlite_tables = (
                    """
                    CREATE TABLE IF NOT EXISTS qa_test_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title VARCHAR(240) NOT NULL,
                        app_version VARCHAR(32) NOT NULL DEFAULT '',
                        git_sha VARCHAR(40),
                        scope VARCHAR(64) NOT NULL DEFAULT 'all',
                        modules_json TEXT,
                        status VARCHAR(32) NOT NULL DEFAULT 'in_progress',
                        created_by_id INTEGER,
                        created_at DATETIME,
                        updated_at DATETIME
                    )
                    """,
                    """
                    CREATE TABLE IF NOT EXISTS qa_test_run_results (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        test_run_id INTEGER NOT NULL,
                        test_case_id INTEGER NOT NULL,
                        verdict VARCHAR(20) NOT NULL DEFAULT 'PENDING',
                        checked_steps_json TEXT,
                        notes TEXT,
                        reason TEXT,
                        evidence_screenshot TEXT,
                        bug_report_id INTEGER,
                        tested_by_id INTEGER,
                        duration_sec INTEGER NOT NULL DEFAULT 0,
                        updated_at DATETIME
                    )
                    """,
                )
                for stmt in sqlite_tables:
                    conn.exec_driver_sql(stmt)

                def _sqlite_existing_cols(table_name: str) -> set[str]:
                    rows = conn.exec_driver_sql(f'PRAGMA table_info("{table_name}")').fetchall()
                    return {str(r[1]) for r in rows}

                rr_cols = _sqlite_existing_cols("qa_test_run_results")
                if rr_cols:
                    for col, ddl in (
                        ("reason", "TEXT"),
                        ("evidence_screenshot", "TEXT"),
                        ("step_index", "INTEGER"),
                        ("step_label", "VARCHAR(255)"),
                    ):
                        if col not in rr_cols:
                            conn.exec_driver_sql(f"ALTER TABLE qa_test_run_results ADD COLUMN {col} {ddl}")

                tc_cols = _sqlite_existing_cols("test_cases")
                if tc_cols:
                    for col, ddl in (
                        ("priority", "VARCHAR(8) DEFAULT 'P2'"),
                        ("target_url", "VARCHAR(500)"),
                        ("required_role", "VARCHAR(32)"),
                        ("code", "VARCHAR(64)"),
                        ("sandbox_profile", "VARCHAR(64)"),
                        ("sandbox_preset", "VARCHAR(64)"),
                        ("start_url", "VARCHAR(500)"),
                        ("preconditions", "TEXT"),
                        ("how_to_mark", "TEXT"),
                        ("affected_areas_json", "TEXT"),
                        ("is_archived", "BOOLEAN DEFAULT 0"),
                        ("source_file", "VARCHAR(255)"),
                    ):
                        if col not in tc_cols:
                            conn.exec_driver_sql(f"ALTER TABLE test_cases ADD COLUMN {col} {ddl}")

                ts_cols = _sqlite_existing_cols("test_steps")
                if ts_cols and "watch_for" not in ts_cols:
                    conn.exec_driver_sql("ALTER TABLE test_steps ADD COLUMN watch_for TEXT")

                br_cols = _sqlite_existing_cols("bug_reports")
                if br_cols:
                    for col, ddl in (
                        ("module", "VARCHAR(100)"),
                        ("blackbox_json", "TEXT"),
                        ("screenshot_data", "TEXT"),
                        ("viewport", "VARCHAR(32)"),
                        ("app_version", "VARCHAR(32)"),
                        ("git_sha", "VARCHAR(40)"),
                        ("actor_role", "VARCHAR(64)"),
                        ("fix_version", "VARCHAR(64)"),
                        ("fix_commit", "VARCHAR(64)"),
                        ("fix_note", "TEXT"),
                        ("step_index", "INTEGER"),
                        ("test_run_id", "INTEGER"),
                    ):
                        if col not in br_cols:
                            conn.exec_driver_sql(f"ALTER TABLE bug_reports ADD COLUMN {col} {ddl}")

        _SCHEMA_ENSURED = True
        return True
    except Exception as exc:
        logger.warning("ensure_qa_v333_schema skipped/failed: %s", exc)
        return False
