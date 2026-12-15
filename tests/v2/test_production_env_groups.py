from __future__ import annotations

import os
import stat

import pytest

from scripts.build_production_env_groups import _parse_env_text, build_groups


def _production_env() -> str:
    return "\n".join(
        (
            "ENVIRONMENT=production",
            "APP_URL=https://boostudy.ru",
            "DATABASE_URL=postgresql://runtime:runtime-pass@db/boostudy_prod",
            "DATABASE_URL_WORKER=postgresql://worker:worker-pass@db/boostudy_prod",
            "DATABASE_URL_ADMIN=postgresql://admin:admin-pass@db/boostudy_admin",
            "DATABASE_URL_SANDBOX=postgresql://sandbox:sandbox-pass@db/boostudy_sandbox",
            "SANDBOX_URL=https://sandbox.boostudy.ru",
            "DATABASE_URL_TELEGRAM=postgresql://telegram:telegram-pass@db/boostudy_prod",
            "DATABASE_URL_TELEGRAM_QA=postgresql://telegram_qa:telegram-pass@db/boostudy_prod",
            "DATABASE_URL_BEAT=postgresql://beat:beat-pass@db/boostudy_prod",
            "DATABASE_URL_LEGACY=postgresql://legacy:legacy-pass@db/boostudy_prod",
            "DATABASE_MIGRATION_URL=postgresql://migration:migration-pass@db/boostudy_prod",
            "SECRET_KEY=main-key",
            "SECRET_KEY_LEGACY=legacy-key",
            "SECRET_KEY_SANDBOX=sandbox-specific-key",
            "BOT_INTERNAL_TOKEN=internal-token",
            "BOT_INTERNAL_TOKEN_SANDBOX=sandbox-internal-token",
            "PYTHON_TASK_SANDBOX_TOKEN=sandbox-token",
            "REDIS_URL=redis://redis:6379/0",
            "TELEGRAM_BOT_TOKEN=telegram-token",
            "ADMIN_ADMIN_TOKEN=admin-token",
            "PRODUCTION_ADMIN_TOKEN=prod-admin-token",
            "SANDBOX_ADMIN_TOKEN=sandbox-admin-token",
            "GOOGLE_DRIVE_OAUTH_REFRESH_TOKEN=drive-token",
            "GIGACHAT_CREDENTIALS=llm-token",
            "TRAINER_SHARED_SECRET=trainer-token",
            "CROSS_ENV_LOGIN_SECRET=cross-env-token",
            "LIVEKIT_API_SECRET=livekit-token",
        )
    ) + "\n"


def test_service_environment_groups_keep_privileged_tokens_scoped(tmp_path):
    source = tmp_path / ".env"
    source.write_text(_production_env(), encoding="utf-8")
    os.chmod(source, 0o600)

    paths = build_groups(source, tmp_path)
    groups = {path.name: _parse_env_text(path.read_text(encoding="utf-8")) for path in paths}
    assert stat.S_IMODE((tmp_path / ".env.admin").stat().st_mode) == 0o600
    assert groups[".env.admin"]["DATABASE_URL"].startswith("postgresql://admin:")
    assert groups[".env.admin"]["DATABASE_URL"].endswith("/boostudy_admin")
    assert groups[".env.admin"]["ADMIN_ADMIN_TOKEN"] == "admin-token"
    assert groups[".env.worker"]["DATABASE_URL"].startswith("postgresql://worker:")
    assert "DATABASE_MIGRATION_URL" not in groups[".env.worker"]
    assert groups[".env.web_runtime"]["PRODUCTION_ADMIN_TOKEN"] == "prod-admin-token"
    assert groups[".env.web_runtime"]["TRAINER_SHARED_SECRET"] == "trainer-token"
    assert groups[".env.web_runtime"]["CROSS_ENV_LOGIN_SECRET"] == "cross-env-token"
    assert "TRAINER_SHARED_SECRET" not in groups[".env.worker"]
    assert "CROSS_ENV_LOGIN_SECRET" not in groups[".env.worker"]
    assert "PRODUCTION_ADMIN_TOKEN" not in groups[".env.worker"]
    assert "ADMIN_ADMIN_TOKEN" not in groups[".env.web_runtime"]
    assert "SANDBOX_ADMIN_TOKEN" not in groups[".env.web_runtime"]
    assert "TELEGRAM_BOT_TOKEN" not in groups[".env.sandbox"]
    assert "LIVEKIT_API_SECRET" not in groups[".env.sandbox"]
    assert groups[".env.sandbox"]["DATABASE_URL"].startswith("postgresql://sandbox:")
    assert groups[".env.sandbox"]["APP_URL"] == "https://sandbox.boostudy.ru"
    assert groups[".env.sandbox"]["SECRET_KEY"] == "sandbox-specific-key"
    assert groups[".env.sandbox"]["BOT_INTERNAL_TOKEN"] == "sandbox-internal-token"
    assert groups[".env.sandbox"]["SECRET_KEY"] != groups[".env.admin"]["SECRET_KEY"]
    assert groups[".env.sandbox"]["BOT_INTERNAL_TOKEN"] != groups[".env.admin"]["BOT_INTERNAL_TOKEN"]
    assert "REDIS_URL" not in groups[".env.sandbox"]
    assert "CELERY_BROKER_URL" not in groups[".env.sandbox"]
    assert "CELERY_RESULT_BACKEND" not in groups[".env.sandbox"]


def test_sandbox_only_generation_does_not_rewrite_other_service_groups(tmp_path):
    source = tmp_path / ".env"
    source.write_text(_production_env(), encoding="utf-8")
    os.chmod(source, 0o600)

    paths = build_groups(source, tmp_path, services=("sandbox",))

    assert [path.name for path in paths] == [".env.sandbox"]
    assert not (tmp_path / ".env.admin").exists()


def test_environment_groups_validate_all_sources_before_writing(tmp_path):
    source = tmp_path / ".env"
    source.write_text("ENVIRONMENT=production\nAPP_URL=https://boostudy.ru\n", encoding="utf-8")
    os.chmod(source, 0o600)

    with pytest.raises(ValueError, match="required service environment values"):
        build_groups(source, tmp_path)

    assert not list(tmp_path.glob(".env.*"))
