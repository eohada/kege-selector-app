from types import SimpleNamespace
from urllib.parse import urlsplit

from scripts.prepare_production_credentials import (
    ROLE_DATABASES,
    _run,
    _grant_sql,
    _role_sql,
    parse_env,
    replace_env_values,
    rewrite_database_url,
)


def test_database_url_rewrite_preserves_database_host_and_options():
    rewritten = rewrite_database_url(
        "postgresql://old:old-pass@[2001:db8::2]:5432/boostudy_prod?sslmode=require",
        "boostudy_runtime",
        "new-secret-value",
        "boostudy_prod",
    )
    parsed = urlsplit(rewritten)

    assert parsed.scheme == "postgresql"
    assert parsed.username == "boostudy_runtime"
    assert parsed.password == "new-secret-value"
    assert parsed.hostname == "2001:db8::2"
    assert parsed.port == 5432
    assert parsed.path == "/boostudy_prod"
    assert parsed.query == "sslmode=require"


def test_runtime_roles_preserve_database_boundaries():
    assert ROLE_DATABASES["boostudy_runtime"] == "boostudy_prod"
    assert ROLE_DATABASES["boostudy_admin_runtime"] == "boostudy_admin"
    assert ROLE_DATABASES["boostudy_sandbox_runtime"] == "boostudy_sandbox"
    assert set(ROLE_DATABASES.values()) == {
        "boostudy_prod",
        "boostudy_admin",
        "boostudy_sandbox",
    }


def test_env_update_keeps_unrelated_values_and_replaces_duplicate_keys():
    original = "# keep this comment\nAPP_URL=https://boostudy.ru\nSECRET_KEY=old\nSECRET_KEY=duplicate\n"

    updated = replace_env_values(original, {"SECRET_KEY": "fresh", "DATABASE_URL": "postgresql://runtime@db/boostudy_prod"})
    values = parse_env(updated)

    assert values["APP_URL"] == "https://boostudy.ru"
    assert values["SECRET_KEY"] == "fresh"
    assert values["DATABASE_URL"].endswith("/boostudy_prod")
    assert updated.count("SECRET_KEY=") == 1
    assert "# keep this comment" in updated


def test_grants_limit_service_roles_to_dml_and_schema_usage():
    sql = _grant_sql("boostudy_prod", ["boostudy_runtime"])

    assert "REVOKE CONNECT ON DATABASE boostudy_prod FROM PUBLIC" in sql
    assert "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES" in sql
    assert "GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES" in sql
    assert "REVOKE CREATE ON SCHEMA public FROM PUBLIC" in sql
    assert "GRANT ALL" not in sql


def test_role_setup_is_nonprivileged_and_safe_to_retry():
    password = "synthetic-test-secret"
    initial = _role_sql({"boostudy_runtime": password}, set())
    retry = _role_sql({"boostudy_runtime": password}, {"boostudy_runtime"})

    assert "CREATE ROLE boostudy_runtime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION" in initial
    assert "ALTER ROLE boostudy_runtime WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION" in retry


def test_compose_validation_overrides_database_bootstrap_values(monkeypatch):
    captured = {}

    def fake_run(command, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("scripts.prepare_production_credentials.subprocess.run", fake_run)

    _run(["docker", "compose", "config", "--quiet"], label="compose validation", extra_env={"POSTGRES_USER": "config-only"})

    assert captured["env"]["POSTGRES_USER"] == "config-only"
