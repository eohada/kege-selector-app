#!/usr/bin/env python3
"""Build root-only, service-scoped Compose environment files from .env."""
from __future__ import annotations

import argparse
import os
import re
import stat
import sys
import uuid
from pathlib import Path


KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
APP_KEYS = (
    "APP_URL",
    "APP_OPEN_URL",
    "ADMIN_URL",
    "PRODUCTION_URL",
    "PROD_URL",
    "SANDBOX_URL",
    "TRAINER_URL",
    "TRAINER_ENABLED",
    "REDIS_URL",
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND",
    "BOT_INTERNAL_TOKEN",
    "PYTHON_TASK_SANDBOX_URL",
    "PYTHON_TASK_SANDBOX_TOKEN",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_BOT_USERNAME",
    "TELEGRAM_PROXY_URL",
    "TELEGRAM_WEBHOOK_BASE_URL",
    "TELEGRAM_MINI_APP_URL",
    "GIGACHAT_CREDENTIALS",
    "MIRO_ACCESS_TOKEN",
    "MIRO_CLIENT_ID",
    "MIRO_CLIENT_SECRET",
    "MIRO_REDIRECT_URI",
    "DAILY_API_KEY",
    "DAILY_API_URL",
    "LIVEKIT_URL",
    "LIVEKIT_API_KEY",
    "LIVEKIT_API_SECRET",
    "LIVEKIT_MODE",
    "LIVEKIT_PILOT_USER_IDS",
    "GOOGLE_DRIVE_FOLDER_ID",
    "GOOGLE_DRIVE_OAUTH_CLIENT_JSON",
    "GOOGLE_DRIVE_OAUTH_CLIENT_FILE",
    "GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN",
    "GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON",
    "GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE",
    "STORAGE_BACKEND",
    "S3_ENDPOINT_URL",
    "S3_ACCESS_KEY",
    "S3_SECRET_KEY",
    "S3_BUCKET",
    "AVATAR_UPLOAD_ROOT",
    "COVER_UPLOAD_ROOT",
    "THEORY_UPLOAD_ROOT",
    "LESSON_UPLOAD_ROOT",
    "TASK_ATTACHMENTS_ROOT",
    "ANSWER_ATTACHMENTS_ROOT",
    "GUEST_MAX_FILE_BYTES",
    "GUEST_MAX_UPLOAD_BYTES",
    "MAINTENANCE_ENABLED",
)


def _parse_env_text(contents: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in contents.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("export "):
            stripped = stripped[7:].lstrip()
        key, separator, raw_value = stripped.partition("=")
        if not separator or not KEY_PATTERN.fullmatch(key):
            continue
        values[key] = raw_value
    return values


def _group_specs() -> dict[str, tuple[dict[str, str], tuple[str, ...]]]:
    app = {key: key for key in APP_KEYS}
    app.update(
        {
            "ENVIRONMENT": "ENVIRONMENT",
            "FLASK_ENV": "ENVIRONMENT",
            "DATABASE_URL": "DATABASE_URL",
            "SECRET_KEY": "SECRET_KEY",
        }
    )

    web_runtime = dict(app)
    web_runtime["PRODUCTION_ADMIN_TOKEN"] = "PRODUCTION_ADMIN_TOKEN"
    web_runtime["TRAINER_SHARED_SECRET"] = "TRAINER_SHARED_SECRET"
    web_runtime["CROSS_ENV_LOGIN_SECRET"] = "CROSS_ENV_LOGIN_SECRET"

    web_legacy = dict(app)
    web_legacy["SECRET_KEY"] = "SECRET_KEY_LEGACY"
    web_legacy["DATABASE_URL"] = "DATABASE_URL_LEGACY"
    web_legacy["PRODUCTION_ADMIN_TOKEN"] = "PRODUCTION_ADMIN_TOKEN"
    web_legacy["TRAINER_SHARED_SECRET"] = "TRAINER_SHARED_SECRET"
    web_legacy["CROSS_ENV_LOGIN_SECRET"] = "CROSS_ENV_LOGIN_SECRET"

    admin = {
        key: key
        for key in (
            "APP_URL",
            "APP_OPEN_URL",
            "ADMIN_URL",
            "PRODUCTION_URL",
            "PROD_URL",
            "SANDBOX_URL",
            "TRAINER_URL",
            "TRAINER_SHARED_SECRET",
            "CROSS_ENV_LOGIN_SECRET",
            "REDIS_URL",
            "CELERY_BROKER_URL",
            "CELERY_RESULT_BACKEND",
            "BOT_INTERNAL_TOKEN",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_USERNAME",
            "TELEGRAM_PROXY_URL",
            "GIGACHAT_CREDENTIALS",
            "GOOGLE_DRIVE_FOLDER_ID",
            "GOOGLE_DRIVE_OAUTH_CLIENT_JSON",
            "GOOGLE_DRIVE_OAUTH_CLIENT_FILE",
            "GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN",
            "GOOGLE_DRIVE_SERVICE_ACCOUNT_JSON",
            "GOOGLE_DRIVE_SERVICE_ACCOUNT_FILE",
            "STORAGE_BACKEND",
            "AVATAR_UPLOAD_ROOT",
            "COVER_UPLOAD_ROOT",
            "THEORY_UPLOAD_ROOT",
            "LESSON_UPLOAD_ROOT",
            "TASK_ATTACHMENTS_ROOT",
            "ANSWER_ATTACHMENTS_ROOT",
        )
    }
    admin.update(
        {
            "DATABASE_URL": "DATABASE_URL_ADMIN",
            "SECRET_KEY": "SECRET_KEY_LEGACY",
            "ADMIN_ADMIN_TOKEN": "ADMIN_ADMIN_TOKEN",
            "PRODUCTION_ADMIN_TOKEN": "PRODUCTION_ADMIN_TOKEN",
            "SANDBOX_ADMIN_TOKEN": "SANDBOX_ADMIN_TOKEN",
            "ENVIRONMENT": "ENVIRONMENT",
            "FLASK_ENV": "ENVIRONMENT",
        }
    )

    sandbox = {
        key: source
        for key, source in (
            ("APP_URL", "SANDBOX_URL"),
            ("REDIS_URL", "REDIS_URL"),
            ("CELERY_BROKER_URL", "CELERY_BROKER_URL"),
            ("CELERY_RESULT_BACKEND", "CELERY_RESULT_BACKEND"),
            ("BOT_INTERNAL_TOKEN", "BOT_INTERNAL_TOKEN_SANDBOX"),
            ("PYTHON_TASK_SANDBOX_URL", "PYTHON_TASK_SANDBOX_URL"),
            ("PYTHON_TASK_SANDBOX_TOKEN", "PYTHON_TASK_SANDBOX_TOKEN"),
            ("CROSS_ENV_LOGIN_SECRET", "CROSS_ENV_LOGIN_SECRET"),
            ("ADMIN_URL", "ADMIN_URL"),
        )
    }
    sandbox.update(
        {
            "DATABASE_URL": "DATABASE_URL_SANDBOX",
            "SECRET_KEY": "SECRET_KEY_SANDBOX",
            "SANDBOX_ADMIN_TOKEN": "SANDBOX_ADMIN_TOKEN",
            "ENVIRONMENT": "ADMIN_ENV",
            "FLASK_ENV": "ADMIN_ENV",
            "IS_SANDBOX": "IS_SANDBOX",
        }
    )

    worker = dict(app)
    worker["SECRET_KEY"] = "SECRET_KEY"
    worker["DATABASE_URL"] = "DATABASE_URL_WORKER"

    telegram = {
        key: key
        for key in (
            "APP_URL",
            "APP_OPEN_URL",
            "REDIS_URL",
            "CELERY_BROKER_URL",
            "CELERY_RESULT_BACKEND",
            "BOT_INTERNAL_TOKEN",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_BOT_USERNAME",
            "TELEGRAM_PROXY_URL",
            "TELEGRAM_WEBHOOK_BASE_URL",
            "TELEGRAM_MINI_APP_URL",
        )
    }
    telegram.update(
        {
            "DATABASE_URL": "DATABASE_URL_TELEGRAM",
            "SECRET_KEY": "SECRET_KEY",
            "ENVIRONMENT": "ENVIRONMENT",
            "FLASK_ENV": "ENVIRONMENT",
        }
    )

    telegram_qa = {
        key: key
        for key in (
            "APP_URL",
            "APP_OPEN_URL",
            "REDIS_URL",
            "CELERY_BROKER_URL",
            "CELERY_RESULT_BACKEND",
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_QA_BOT_TOKEN",
            "QA_BOT_TOKEN",
        )
    }
    telegram_qa.update(
        {
            "DATABASE_URL": "DATABASE_URL_TELEGRAM_QA",
            "SECRET_KEY": "SECRET_KEY_LEGACY",
            "ENVIRONMENT": "ENVIRONMENT",
            "FLASK_ENV": "ENVIRONMENT",
        }
    )

    beat = {
        "APP_URL": "APP_URL",
        "REDIS_URL": "REDIS_URL",
        "CELERY_BROKER_URL": "CELERY_BROKER_URL",
        "CELERY_RESULT_BACKEND": "CELERY_RESULT_BACKEND",
        "DATABASE_URL": "DATABASE_URL_BEAT",
        "SECRET_KEY": "SECRET_KEY_LEGACY",
        "ENVIRONMENT": "ENVIRONMENT",
        "FLASK_ENV": "ENVIRONMENT",
    }

    trainer = {
        key: key
        for key in (
            "APP_URL",
            "TRAINER_URL",
            "TRAINER_SHARED_SECRET",
            "TRAINER_ENABLED",
            "GIGACHAT_CREDENTIALS",
            "PYTHON_TASK_SANDBOX_URL",
            "PYTHON_TASK_SANDBOX_TOKEN",
        )
    }
    trainer.update({"ENVIRONMENT": "ENVIRONMENT", "FLASK_ENV": "ENVIRONMENT"})

    return {
        ".env.web_runtime": (
            web_runtime,
            (
                "DATABASE_URL",
                "SECRET_KEY",
                "BOT_INTERNAL_TOKEN",
                "PYTHON_TASK_SANDBOX_TOKEN",
                "PRODUCTION_ADMIN_TOKEN",
                "TRAINER_SHARED_SECRET",
                "CROSS_ENV_LOGIN_SECRET",
                "REDIS_URL",
                "APP_URL",
            ),
        ),
        ".env.web_legacy": (
            web_legacy,
            (
                "DATABASE_URL_LEGACY",
                "SECRET_KEY_LEGACY",
                "BOT_INTERNAL_TOKEN",
                "PYTHON_TASK_SANDBOX_TOKEN",
                "PRODUCTION_ADMIN_TOKEN",
                "TRAINER_SHARED_SECRET",
                "CROSS_ENV_LOGIN_SECRET",
                "REDIS_URL",
                "APP_URL",
            ),
        ),
        ".env.admin": (
            admin,
            (
                "DATABASE_URL_ADMIN",
                "SECRET_KEY_LEGACY",
                "BOT_INTERNAL_TOKEN",
                "TELEGRAM_BOT_TOKEN",
                "TRAINER_SHARED_SECRET",
                "CROSS_ENV_LOGIN_SECRET",
                "REDIS_URL",
                "APP_URL",
            ),
        ),
        ".env.sandbox": (
            sandbox,
            (
                "DATABASE_URL_SANDBOX",
                "SECRET_KEY_SANDBOX",
                "BOT_INTERNAL_TOKEN_SANDBOX",
                "CROSS_ENV_LOGIN_SECRET",
                "REDIS_URL",
                "SANDBOX_URL",
            ),
        ),
        ".env.worker": (
            worker,
            (
                "DATABASE_URL_WORKER",
                "SECRET_KEY",
                "BOT_INTERNAL_TOKEN",
                "PYTHON_TASK_SANDBOX_TOKEN",
                "REDIS_URL",
                "APP_URL",
                "TELEGRAM_BOT_TOKEN",
            ),
        ),
        ".env.telegram": (
            telegram,
            ("DATABASE_URL_TELEGRAM", "SECRET_KEY", "BOT_INTERNAL_TOKEN", "TELEGRAM_BOT_TOKEN", "APP_URL"),
        ),
        ".env.telegram_qa": (
            telegram_qa,
            ("DATABASE_URL_TELEGRAM_QA", "SECRET_KEY_LEGACY", "TELEGRAM_BOT_TOKEN", "APP_URL"),
        ),
        ".env.beat": (beat, ("DATABASE_URL_BEAT", "SECRET_KEY_LEGACY", "REDIS_URL")),
        ".env.trainer": (trainer, ("TRAINER_SHARED_SECRET", "APP_URL")),
    }


def build_groups(
    env_file: Path,
    output_dir: Path,
    services: tuple[str, ...] | None = None,
) -> tuple[Path, ...]:
    info = env_file.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid():
        raise PermissionError("source environment must be an owned regular file")
    if stat.S_IMODE(info.st_mode) != 0o600:
        raise PermissionError("source environment permissions must be 0600")

    values = _parse_env_text(env_file.read_text(encoding="utf-8"))
    if values.get("ENVIRONMENT", "").strip("\"'").lower() != "production":
        raise ValueError("source environment is not marked production")
    if values.get("APP_URL", "").strip("\"'").rstrip("/") != "https://boostudy.ru":
        raise ValueError("source environment does not identify BooStudy production")

    specs = _group_specs()
    if services is not None:
        requested = tuple(dict.fromkeys(services))
        unknown = set(requested) - {name.removeprefix(".env.") for name in specs}
        if unknown:
            raise ValueError("unknown environment service requested")
        selected = {f".env.{name}" for name in requested}
        specs = {filename: spec for filename, spec in specs.items() if filename in selected}
        if not specs:
            raise ValueError("at least one environment service must be selected")
    missing = sorted(
        source
        for _, required in specs.values()
        for source in required
        if not values.get(source, "").strip()
    )
    if missing:
        raise ValueError("required service environment values are missing: " + ", ".join(sorted(set(missing))))

    output_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory_info = output_dir.lstat()
    if not stat.S_ISDIR(directory_info.st_mode) or directory_info.st_uid != os.geteuid():
        raise PermissionError("output directory is not an owned directory")
    staged: list[tuple[Path, Path]] = []
    try:
        for filename, (mapping, _) in specs.items():
            target = output_dir / filename
            if target.is_symlink():
                raise PermissionError("refusing to replace a symbolic-link environment file")
            temporary = output_dir / f".{filename[1:]}.{uuid.uuid4().hex}.tmp"
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            descriptor = os.open(temporary, flags, 0o600)
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                    for target_key, source_key in mapping.items():
                        raw_value = values.get(source_key)
                        if raw_value is not None and raw_value.strip():
                            stream.write(f"{target_key}={raw_value}\n")
                    stream.flush()
                    os.fsync(stream.fileno())
            except Exception:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
                temporary.unlink(missing_ok=True)
                raise
            staged.append((temporary, target))

        for temporary, target in staged:
            os.replace(temporary, target)
            os.chmod(target, 0o600)
        directory_fd = os.open(output_dir, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except Exception:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)
        raise

    return tuple(output_dir / filename for filename in specs)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-production", action="store_true")
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--output-dir", type=Path, default=Path("."))
    parser.add_argument(
        "--service",
        action="append",
        choices=("web_runtime", "web_legacy", "admin", "sandbox", "worker", "telegram", "telegram_qa", "beat", "trainer"),
        help="generate only the named service file; may be supplied more than once",
    )
    args = parser.parse_args(argv)
    if not args.confirm_production:
        parser.error("--confirm-production is required")
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        parser.error("only root may build production environment groups")

    try:
        paths = build_groups(
            args.env_file,
            args.output_dir,
            tuple(args.service) if args.service else None,
        )
    except Exception as exc:
        print(f"Environment group generation failed ({type(exc).__name__}); details omitted.", file=sys.stderr)
        return 1
    print("Created protected service environment files: " + ", ".join(path.name for path in paths))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
