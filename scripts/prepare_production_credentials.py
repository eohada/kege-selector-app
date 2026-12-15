#!/usr/bin/env python3
"""Prepare private, service-scoped production credentials without restarting services.

Generated credentials stay in root-owned environment files and process memory.
This command never prints credentials or sends them in command arguments.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit


DB_CONTAINER = "boostudy-db-1"
ROLE_DATABASES = {
    "boostudy_runtime": "boostudy_prod",
    "boostudy_worker": "boostudy_prod",
    "boostudy_telegram": "boostudy_prod",
    "boostudy_telegram_qa": "boostudy_prod",
    "boostudy_beat": "boostudy_prod",
    "boostudy_legacy": "boostudy_prod",
    "boostudy_admin_runtime": "boostudy_admin",
    "boostudy_sandbox_runtime": "boostudy_sandbox",
}
DATABASE_CONTAINERS = {
    "boostudy_admin": "boostudy-web_admin-1",
    "boostudy_sandbox": "boostudy-web_sandbox-1",
}
INTERNAL_SECRET_KEYS = (
    "SECRET_KEY",
    "SECRET_KEY_LEGACY",
    "SECRET_KEY_SANDBOX",
    "BOT_INTERNAL_TOKEN",
    "BOT_INTERNAL_TOKEN_SANDBOX",
    "PYTHON_TASK_SANDBOX_TOKEN",
    "CROSS_ENV_LOGIN_SECRET",
    "TRAINER_SHARED_SECRET",
    "ADMIN_ADMIN_TOKEN",
    "PRODUCTION_ADMIN_TOKEN",
    "SANDBOX_ADMIN_TOKEN",
)
MANAGED_DATABASES = ("boostudy_prod", "boostudy_admin", "boostudy_sandbox")


class PreparationError(RuntimeError):
    pass


def parse_env(contents: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in contents.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].lstrip()
        key, separator, value = stripped.partition("=")
        if not separator:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def replace_env_values(contents: str, updates: dict[str, str]) -> str:
    output: list[str] = []
    written: set[str] = set()
    for line in contents.splitlines():
        key, separator, _ = line.partition("=")
        key = key.strip()
        if separator and key in updates:
            if key not in written:
                output.append(f"{key}={updates[key]}")
                written.add(key)
            continue
        output.append(line)
    for key, value in updates.items():
        if key not in written:
            output.append(f"{key}={value}")
    return "\n".join(output) + "\n"


def rewrite_database_url(source: str, role: str, password: str, database: str) -> str:
    parsed = urlsplit(source)
    if parsed.scheme not in {"postgres", "postgresql"} or not parsed.hostname:
        raise ValueError("a PostgreSQL URL with a host is required")
    if parsed.fragment:
        raise ValueError("PostgreSQL URL fragments are not supported")
    hostname = parsed.hostname
    if ":" in hostname and not hostname.startswith("["):
        hostname = f"[{hostname}]"
    port = f":{parsed.port}" if parsed.port else ""
    userinfo = f"{quote(role, safe='')}:{quote(password, safe='')}@"
    return urlunsplit((parsed.scheme, f"{userinfo}{hostname}{port}", f"/{database}", parsed.query, ""))


def _run(
    command: list[str],
    *,
    stdin: str | None = None,
    label: str,
    extra_env: dict[str, str] | None = None,
) -> str:
    run_env = None
    if extra_env:
        run_env = os.environ.copy()
        run_env.update(extra_env)
    try:
        result = subprocess.run(
            command,
            input=stdin,
            text=True,
            capture_output=True,
            check=False,
            env=run_env,
        )
    except Exception as exc:
        raise PreparationError(f"{label} could not run ({type(exc).__name__})") from None
    if result.returncode:
        raise PreparationError(f"{label} failed; diagnostic output suppressed")
    return result.stdout.strip()


def _database_url_from_container(container: str) -> str:
    raw = _run(["docker", "inspect", container], label="container inspection")
    try:
        inspected = json.loads(raw)[0]
        entries = inspected["Config"]["Env"]
        value = next(entry.split("=", 1)[1] for entry in entries if entry.startswith("DATABASE_URL="))
    except Exception:
        raise PreparationError(f"{container} does not expose a database URL") from None
    parsed = urlsplit(value)
    if not parsed.hostname:
        raise PreparationError(f"{container} database URL is invalid")
    return value


def _psql(database: str, sql: str) -> str:
    return _run(
        [
            "docker", "exec", "-i", "-u", "postgres", DB_CONTAINER,
            "psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-U", "boostudy_user",
            "-d", database, "-Atc", sql,
        ],
        label="PostgreSQL preflight",
    )


def _validate_backup(backup_dir: Path) -> None:
    marker = backup_dir / "INTEGRITY-CHECKED.txt"
    info = marker.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600:
        raise PreparationError("verified backup marker is not a protected root-owned file")
    fields = parse_env(marker.read_text(encoding="utf-8"))
    checked = fields.get("integrity_checked_utc", "")
    try:
        checked_at = datetime.fromisoformat(checked.replace("Z", "+00:00"))
    except ValueError:
        raise PreparationError("verified backup timestamp is invalid") from None
    age = datetime.now(timezone.utc) - checked_at.astimezone(timezone.utc)
    if age.total_seconds() < 0 or age.total_seconds() > 6 * 60 * 60:
        raise PreparationError("verified backup is older than six hours")


def _role_sql(passwords: dict[str, str], existing_roles: set[str]) -> str:
    statements = ["BEGIN;"]
    for role, password in passwords.items():
        if role not in existing_roles:
            statements.append(
                f"CREATE ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                f"NOREPLICATION PASSWORD '{password}';"
            )
        else:
            statements.append(
                f"ALTER ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE "
                f"NOREPLICATION PASSWORD '{password}';"
            )
    statements.append("COMMIT;")
    return "\n".join(statements) + "\n"


def _grant_sql(database: str, roles: list[str]) -> str:
    role_list = ", ".join(roles)
    statements = [
        "BEGIN;",
        f"REVOKE CONNECT ON DATABASE {database} FROM PUBLIC;",
        f"GRANT CONNECT ON DATABASE {database} TO boostudy_user, {role_list};",
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC;",
    ]
    for role in roles:
        statements.extend(
            [
                f"GRANT USAGE ON SCHEMA public TO {role};",
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role};",
                f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {role};",
                f"ALTER DEFAULT PRIVILEGES FOR ROLE boostudy_user IN SCHEMA public "
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role};",
                f"ALTER DEFAULT PRIVILEGES FOR ROLE boostudy_user IN SCHEMA public "
                f"GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {role};",
            ]
        )
    statements.extend(("COMMIT;", ""))
    return "\n".join(statements)


def _check_database_role(
    role: str,
    database: str,
    expected_databases: set[str],
    password: str,
    temp_path: Path,
) -> None:
    lines = [f"127.0.0.1:5432:{database}:{role}:{password}"]
    lines.extend(
        f"127.0.0.1:5432:{other}:{role}:{password}"
        for other in MANAGED_DATABASES
        if other != database
    )
    descriptor = os.open(
        temp_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    container_path = f"/dev/shm/.r-a01-pgpass-{uuid.uuid4().hex}"
    try:
        _run(["docker", "cp", str(temp_path), f"{DB_CONTAINER}:{container_path}"], label="temporary database authentication setup")
        query = (
            "SELECT current_user || '|' || current_database() || '|' || "
            "current_setting('is_superuser') || '|' || "
            "has_database_privilege(current_user, current_database(), 'CONNECT')::text || '|' || "
            "has_schema_privilege(current_user, 'public', 'USAGE')::text || '|' || "
            "has_schema_privilege(current_user, 'public', 'CREATE')::text"
        )
        result = _run(
            [
                "docker", "exec", "-u", "root", "-e", f"PGPASSFILE={container_path}",
                DB_CONTAINER, "psql", "-X", "-w", "-h", "127.0.0.1", "-p", "5432",
                "-U", role, "-d", database, "-Atc", query,
            ],
            label="service database authentication check",
        )
        parts = result.split("|")
        if len(parts) != 6 or parts != [role, database, "off", "true", "true", "false"]:
            raise PreparationError(f"{role} on {database} failed its database privilege check")

        other_db_query = "SELECT " + ",".join(
            f"has_database_privilege(current_user, '{other}', 'CONNECT')::text"
            for other in MANAGED_DATABASES
        )
        other_result = _run(
            [
                "docker", "exec", "-u", "root", "-e", f"PGPASSFILE={container_path}",
                DB_CONTAINER, "psql", "-X", "-w", "-h", "127.0.0.1", "-p", "5432",
                "-U", role, "-d", database, "-Atc", other_db_query,
            ],
            label="service database boundary check",
        )
        allowed = {name for name, value in zip(MANAGED_DATABASES, other_result.split("|")) if value == "true"}
        if allowed != expected_databases:
            raise PreparationError(f"{role} can access an unexpected application database")
    finally:
        subprocess.run(
            ["docker", "exec", "-u", "root", DB_CONTAINER, "rm", "-f", container_path],
            capture_output=True,
            check=False,
        )
        temp_path.unlink(missing_ok=True)


def _atomic_write(path: Path, contents: str) -> None:
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(contents)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    except Exception:
        try:
            os.close(descriptor)
        except OSError:
            pass
        Path(temporary).unlink(missing_ok=True)
        raise


def prepare(app_dir: Path, backup_dir: Path, group_builder: Path) -> None:
    if os.geteuid() != 0:
        raise PreparationError("this operation is root-only")
    os.chdir(app_dir)
    env_path = app_dir / ".env"
    env_info = env_path.lstat()
    if not stat.S_ISREG(env_info.st_mode) or env_info.st_uid != 0 or stat.S_IMODE(env_info.st_mode) != 0o600:
        raise PreparationError("production .env must be a protected root-owned regular file")
    _validate_backup(backup_dir)
    if shutil.disk_usage(app_dir).free < 5 * 1024**3:
        raise PreparationError("less than 5 GiB is available for safe production work")

    original_text = env_path.read_text(encoding="utf-8")
    source = parse_env(original_text)
    if source.get("ENVIRONMENT", "").lower() != "production" or source.get("APP_URL", "").rstrip("/") != "https://boostudy.ru":
        raise PreparationError("environment guard did not identify BooStudy production")
    root_db_url = source.get("DATABASE_URL", "")
    root_db_parts = urlsplit(root_db_url)
    if root_db_parts.path.rstrip("/") != "/boostudy_prod" or root_db_parts.username != "boostudy_user":
        raise PreparationError("DATABASE_URL does not target boostudy_prod")
    migration_url = source.get("DATABASE_MIGRATION_URL") or root_db_url
    migration_parts = urlsplit(migration_url)
    if migration_parts.path.rstrip("/") != "/boostudy_prod" or migration_parts.username != "boostudy_user":
        raise PreparationError("the root-only migration URL must use the existing production migration identity")

    active_lessons = _psql(
        "boostudy_prod",
        "SELECT count(*) FROM \"Lessons\" WHERE status = 'in_progress' "
        "OR (status = 'planned' AND lesson_date >= now() - interval '30 minutes' "
        "AND lesson_date <= now() + interval '10 minutes')",
    )
    if active_lessons != "0":
        raise PreparationError("active or imminently starting lessons prevent credential staging")
    expected_role_sql = ",".join(f"'{role}'" for role in ROLE_DATABASES)
    inventory = _psql(
        "boostudy_prod",
        "SELECT count(*) FILTER (WHERE rolcanlogin AND rolname <> 'boostudy_user' "
        f"AND rolname NOT IN ({expected_role_sql}))::text || '|' || "
        "coalesce(bool_or(rolsuper) FILTER (WHERE rolname = 'boostudy_user'), false)::text FROM pg_roles",
    )
    if inventory != "0|true":
        raise PreparationError("PostgreSQL login-role inventory changed; manual review is required")
    role_rows = _psql(
        "boostudy_prod",
        "SELECT rolname || '|' || rolcanlogin::text || '|' || rolsuper::text || '|' || "
        "rolcreatedb::text || '|' || rolcreaterole::text "
        f"FROM pg_roles WHERE rolname IN ({expected_role_sql}) ORDER BY rolname",
    )
    existing_roles: set[str] = set()
    for row in filter(None, role_rows.splitlines()):
        parts = row.split("|")
        if len(parts) != 5 or parts[1:] != ["true", "false", "false", "false"]:
            raise PreparationError("an existing service role has unexpected privileges")
        existing_roles.add(parts[0])
    database_rows = _psql(
        "boostudy_prod",
        "SELECT count(*) FROM pg_database WHERE datname IN (" + ",".join(f"'{db}'" for db in MANAGED_DATABASES) + ")",
    )
    if database_rows != str(len(MANAGED_DATABASES)):
        raise PreparationError("a managed application database is missing")

    admin_url = _database_url_from_container(DATABASE_CONTAINERS["boostudy_admin"])
    sandbox_url = _database_url_from_container(DATABASE_CONTAINERS["boostudy_sandbox"])
    root_parts = root_db_parts
    for database, value in (("boostudy_admin", admin_url), ("boostudy_sandbox", sandbox_url)):
        parsed = urlsplit(value)
        if parsed.path.rstrip("/") != f"/{database}" or (parsed.hostname, parsed.port) != (root_parts.hostname, root_parts.port):
            raise PreparationError(f"the existing {database} connection boundary differs from the production source")

    role_passwords = {role: secrets.token_urlsafe(48) for role in ROLE_DATABASES}
    updates: dict[str, str] = {}
    for role, database in ROLE_DATABASES.items():
        seed = {"boostudy_prod": root_db_url, "boostudy_admin": admin_url, "boostudy_sandbox": sandbox_url}[database]
        updates[f"DATABASE_URL_{role.removeprefix('boostudy_').upper()}"] = rewrite_database_url(
            seed, role, role_passwords[role], database
        )
    updates["DATABASE_URL"] = updates["DATABASE_URL_RUNTIME"]
    updates["DATABASE_MIGRATION_URL"] = migration_url
    updates.pop("DATABASE_URL_RUNTIME")
    for key in INTERNAL_SECRET_KEYS:
        updates[key] = secrets.token_urlsafe(64)

    # Keep one stable service-variable spelling for Compose and environment groups.
    role_to_env = {
        "boostudy_runtime": "DATABASE_URL",
        "boostudy_worker": "DATABASE_URL_WORKER",
        "boostudy_telegram": "DATABASE_URL_TELEGRAM",
        "boostudy_telegram_qa": "DATABASE_URL_TELEGRAM_QA",
        "boostudy_beat": "DATABASE_URL_BEAT",
        "boostudy_legacy": "DATABASE_URL_LEGACY",
        "boostudy_admin_runtime": "DATABASE_URL_ADMIN",
        "boostudy_sandbox_runtime": "DATABASE_URL_SANDBOX",
    }
    for role, env_key in role_to_env.items():
        if env_key == "DATABASE_URL":
            continue
        generated_key = f"DATABASE_URL_{role.removeprefix('boostudy_').upper()}"
        updates[env_key] = updates.pop(generated_key)

    staged_env = app_dir / f".env-credentials-{uuid.uuid4().hex}"
    staged_dir = app_dir / f".env-groups-{uuid.uuid4().hex}"
    staged_groups: list[Path] = []
    original_groups: dict[Path, tuple[str, int] | None] = {}
    try:
        _atomic_write(staged_env, replace_env_values(original_text, updates))
        spec = importlib.util.spec_from_file_location("env_group_builder", group_builder)
        if spec is None or spec.loader is None:
            raise PreparationError("service environment builder is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        try:
            staged_groups = list(module.build_groups(staged_env, staged_dir))
        except ValueError as exc:
            raise PreparationError(str(exc)) from None

        managed_paths = [env_path, *(app_dir / path.name for path in staged_groups)]
        for path in managed_paths:
            if path.exists():
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600:
                    raise PreparationError("an existing production environment file has unsafe ownership or mode")
                original_groups[path] = (path.read_text(encoding="utf-8"), stat.S_IMODE(info.st_mode))
            else:
                original_groups[path] = None

        _atomic_write(env_path, staged_env.read_text(encoding="utf-8"))
        for staged in staged_groups:
            target = app_dir / staged.name
            os.replace(staged, target)
            os.chmod(target, 0o600)

        config_only_values = {
            "POSTGRES_USER": "config-validation-only",
            "POSTGRES_PASSWORD": "config-validation-only",
        }
        _run(
            ["docker", "compose", "-f", "docker-compose.yml", "config", "--quiet"],
            label="primary Compose validation",
            extra_env=config_only_values,
        )
        _run(
            ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.bluegreen.yml", "config", "--quiet"],
            label="blue-green Compose validation",
            extra_env=config_only_values,
        )
        _run(
            ["docker", "compose", "-f", "docker-compose.yml", "-f", "docker-compose.celery-worker.yml", "config", "--quiet"],
            label="Celery Compose validation",
            extra_env=config_only_values,
        )

        _run(
        ["docker", "exec", "-i", "-u", "postgres", DB_CONTAINER, "psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-U", "boostudy_user", "-d", "boostudy_prod"],
            stdin=_role_sql(role_passwords, existing_roles),
            label="service database role preparation",
        )
        for database in MANAGED_DATABASES:
            roles = [role for role, target in ROLE_DATABASES.items() if target == database]
            _run(
            ["docker", "exec", "-i", "-u", "postgres", DB_CONTAINER, "psql", "-X", "-w", "-v", "ON_ERROR_STOP=1", "-U", "boostudy_user", "-d", database],
                stdin=_grant_sql(database, roles),
                label="service database grants",
            )

        with tempfile.TemporaryDirectory(prefix="boostudy-role-check-", dir="/dev/shm") as temp_dir:
            for role, database in ROLE_DATABASES.items():
                _check_database_role(
                    role,
                    database,
                    {database},
                    role_passwords[role],
                    Path(temp_dir) / f"{role}.pgpass",
                )
    except Exception:
        for path, prior in original_groups.items():
            if prior is None:
                path.unlink(missing_ok=True)
            else:
                _atomic_write(path, prior[0])
                os.chmod(path, prior[1])
        raise
    finally:
        staged_env.unlink(missing_ok=True)
        shutil.rmtree(staged_dir, ignore_errors=True)

    print("Service-specific credentials and protected environment groups are staged; no service was restarted.")
    print("The former superuser password remains only in DATABASE_MIGRATION_URL and already-running containers pending the controlled rollout.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-production", action="store_true")
    parser.add_argument("--app-dir", type=Path, default=Path("/opt/boostudy"))
    parser.add_argument("--backup-dir", type=Path, required=True)
    parser.add_argument("--group-builder", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.confirm_production:
        parser.error("--confirm-production is required")
    try:
        prepare(args.app_dir, args.backup_dir, args.group_builder)
    except PreparationError as exc:
        print(f"Production credential preparation stopped: {exc}", file=sys.stderr)
    except Exception as exc:
        print(f"Production credential preparation stopped ({type(exc).__name__}); details omitted.", file=sys.stderr)
        return 1
    else:
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
