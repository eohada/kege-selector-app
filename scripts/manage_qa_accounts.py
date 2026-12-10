#!/usr/bin/env python3
"""Safe CLI for creating, seeding, refreshing, and resetting QA acceptance accounts.

Explicit invocation only — never auto-runs on application startup.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app
from app.qa.acceptance_seed import (
    QASeedSafetyError,
    ensure_safe_environment,
    ensure_soon_lesson,
    get_qa_acceptance_status,
    refresh_qa_dates,
    reset_qa_acceptance,
    resolve_credentials,
    seed_qa_acceptance,
)


def _write_credentials_file(path_str: str, creds) -> None:
    p = Path(path_str)
    p.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(p.parent, 0o700)
    payload = {
        "teacher": {"username": creds.teacher_username, "password": creds.teacher_password},
        "student": {"username": creds.student_username, "password": creds.student_password},
    }
    fd, temp_path = tempfile.mkstemp(prefix=".qa-credentials-", dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_path, 0o600)
        os.replace(temp_path, p)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _assert_database_target(app, target_env: str, expected_host: str | None, expected_name: str | None) -> None:
    if target_env != "production":
        return
    if not expected_host or not expected_name:
        raise RuntimeError("Production mutations require --expected-db-host and --expected-db-name.")
    configured_environment = str(app.config.get("ENVIRONMENT") or os.getenv("ENVIRONMENT") or "").lower()
    database_url = app.config.get("SQLALCHEMY_DATABASE_URI")
    if configured_environment not in {"production", "prod"} or not database_url:
        raise RuntimeError("Configured application environment is not production.")
    url = make_url(database_url)
    if url.get_backend_name() != "postgresql" or url.host != expected_host or url.database != expected_name:
        raise RuntimeError("Configured database does not match the explicitly approved production target.")
    from app.models import db

    actual_name = db.session.execute(text("SELECT current_database()")).scalar_one()
    if actual_name != expected_name:
        raise RuntimeError("Connected database does not match the explicitly approved production target.")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Manage permanent synthetic QA acceptance accounts for BooStudy.")
    p.add_argument(
        "action",
        choices=["init", "seed", "refresh-dates", "soon-lesson", "reset", "status", "classify-qa"],
        help="Operation to perform cleanly against configured DATABASE_URL.",
    )
    p.add_argument("--env", default=os.environ.get("ENVIRONMENT", "local"), help="Target environment: local|qa|staging|production")
    p.add_argument("--allow-production-qa", action="store_true", help="Explicit confirmation flag required if running against production.")
    p.add_argument("--expected-db-host", default="", help="Required production database host confirmation.")
    p.add_argument("--expected-db-name", default="", help="Required production database name confirmation.")
    p.add_argument("--generate-passwords", action="store_true", help="Generate distinct strong passwords via secrets CSPRNG.")
    p.add_argument("--teacher-password-env", default="QA_TEACHER_PASSWORD", help="Env var holding teacher password.")
    p.add_argument("--student-password-env", default="QA_STUDENT_PASSWORD", help="Env var holding student password.")
    p.add_argument("--credentials-out", default="", help="Optional private file path (chmod 600) to store credentials.")
    p.add_argument("--no-qa-pool", action="store_true", help="Do not mark created users with is_qa_pool=True.")
    p.add_argument("--apply", action="store_true", help="Apply QA classification changes (default for classify-qa is dry-run audit).")
    p.add_argument("--in-minutes", type=int, default=10, help="Minutes until soon-lesson start (for soon-lesson action).")
    p.add_argument("--confirm-reset", action="store_true", help="Required confirmation to purge and re-seed QA acceptance accounts.")
    p.add_argument("--json", action="store_true", help="Output structured JSON.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.action == "status":
        app = create_app()
        with app.app_context():
            out = get_qa_acceptance_status()
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

    if args.action == "classify-qa":
        from app.qa.classification import audit_and_classify_qa_data
        try:
            target_env = ensure_safe_environment(
                args.env,
                runtime_env=os.environ.get("ENVIRONMENT"),
                allow_production_qa=args.allow_production_qa or (not args.apply),
            )
            app = create_app()
            with app.app_context():
                if target_env == "production" or args.expected_db_host or args.expected_db_name:
                    _assert_database_target(app, target_env, args.expected_db_host, args.expected_db_name)
                out = audit_and_classify_qa_data(apply=bool(args.apply))
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        except (QASeedSafetyError, RuntimeError) as err:
            print(f"SAFETY_BLOCKED: {err}", file=sys.stderr)
            return 2

    if args.action in {"refresh-dates", "soon-lesson"}:
        try:
            target_env = ensure_safe_environment(
                args.env,
                runtime_env=os.environ.get("ENVIRONMENT"),
                allow_production_qa=args.allow_production_qa,
            )
            app = create_app()
            with app.app_context():
                _assert_database_target(app, target_env, args.expected_db_host, args.expected_db_name)
                out = refresh_qa_dates() if args.action == "refresh-dates" else ensure_soon_lesson(in_minutes=args.in_minutes)
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        except (QASeedSafetyError, RuntimeError) as err:
            print(f"SAFETY_BLOCKED: {err}", file=sys.stderr)
            return 2

    try:
        target_env = ensure_safe_environment(
            args.env,
            runtime_env=os.environ.get("ENVIRONMENT"),
            allow_production_qa=args.allow_production_qa,
        )
        if args.action == "reset" and not args.confirm_reset:
            raise QASeedSafetyError("Action 'reset' requires --confirm-reset.")
        creds = resolve_credentials(
            target_env=target_env,
            teacher_password=os.environ.get(args.teacher_password_env),
            student_password=os.environ.get(args.student_password_env),
            generate_passwords=args.generate_passwords,
        )
        if target_env == "production" and args.generate_passwords and not args.credentials_out:
            raise QASeedSafetyError("Production-generated passwords must be written to a protected credentials file.")
    except (QASeedSafetyError, RuntimeError) as err:
        print(f"SAFETY_BLOCKED: {err}", file=sys.stderr)
        return 2

    app = create_app()
    try:
        with app.app_context():
            _assert_database_target(app, target_env, args.expected_db_host, args.expected_db_name)
            is_qa_pool = not args.no_qa_pool
            if args.action == "reset":
                summary = reset_qa_acceptance(target_env=target_env, credentials=creds, is_qa_pool=is_qa_pool)
            else:
                summary = seed_qa_acceptance(target_env=target_env, credentials=creds, is_qa_pool=is_qa_pool)
    except (QASeedSafetyError, RuntimeError) as err:
        print(f"SAFETY_BLOCKED: {err}", file=sys.stderr)
        return 2

    if args.credentials_out:
        _write_credentials_file(args.credentials_out, creds)

    result: dict = {"status": "ok", "action": args.action, "summary": summary}
    if creds.generated and not args.credentials_out:
        result["generated_credentials"] = {
            "teacher": {"username": creds.teacher_username, "password": creds.teacher_password},
            "student": {"username": creds.student_username, "password": creds.student_password},
        }
    elif args.credentials_out:
        result["credentials_file"] = str(Path(args.credentials_out).resolve())

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
