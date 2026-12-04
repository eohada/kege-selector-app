"""Regression checks for the production blue-green deployment contract."""
from pathlib import Path


def test_blue_green_deploy_fails_closed_on_orphaned_alembic_history():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )

    assert 'MIGRATION_RECOVERY_ANCHOR' not in script
    assert 'flask db stamp' not in script
    assert 'Migration failed. Traffic was not switched; automatic revision stamping is disabled.' in script
    assert 'flask schema-audit' in script
    assert 'wait_ready "$target"' in script
    assert 'write_nginx_upstream "$target"' in script
    assert script.index('run_expand_only_migrations "$target"') < script.index('write_nginx_upstream "$target"')


def test_blue_green_deploy_keeps_traffic_on_current_service_until_readiness():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    assert script.index('wait_ready "$target"') < script.index('write_nginx_upstream "$target"')


def test_candidate_worker_is_versioned_and_built_before_slot_migration():
    root = Path(__file__).resolve().parents[2]
    compose = (root / 'docker-compose.bluegreen.yml').read_text(encoding='utf-8')
    script = (root / 'scripts' / 'deploy_blue_green.sh').read_text(encoding='utf-8')

    assert 'PYTHON_TASK_SANDBOX_URL: http://python-task-sandbox-a01:8777' in compose
    assert 'python-task-sandbox-a01:' in compose
    assert 'image: boostudy-python-sandbox-controller:2026-12-a01-v1' in compose
    assert 'compose build python-task-sandbox-a01 "$target_service"' in script
    assert script.index('compose build python-task-sandbox-a01 "$target_service"') < script.index(
        'run_expand_only_migrations "$target"'
    )
    assert 'ensure_sandbox_token' in script
    assert script.index('    ensure_sandbox_token\n') < script.index(
        'compose build python-task-sandbox-a01 "$target_service"'
    )


def test_blue_green_rollback_strictly_never_downgrades_database():
    """Rollback policy: NO automated database downgrade during rollback.

    Database schema must remain forward-compatible, with rollback limited to
    traffic redirection back to the previous stable container.
    """
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    rollback_section = script[script.index('rollback() {'):script.index('status() {')]
    assert 'downgrade' not in rollback_section.lower()
    assert 'write_nginx_upstream "$previous"' in rollback_section


def test_staging_preflight_script_exists_and_covers_all_critical_gates():
    """Verify scripts/staging_preflight.sh checks PostgreSQL, Redis, LiveKit, disk, and migrations."""
    preflight = (Path(__file__).resolve().parents[2] / 'scripts' / 'staging_preflight.sh').read_text(
        encoding='utf-8'
    )
    assert 'PostgreSQL' in preflight
    assert 'Redis' in preflight
    assert 'LiveKit' in preflight
    assert 'df -Pk' in preflight
    assert 'flask' in preflight
