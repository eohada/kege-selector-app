"""Regression checks for the production blue-green deployment contract."""
import os
from pathlib import Path
import subprocess

import pytest
import yaml

pytestmark = pytest.mark.live_infra


def test_celery_worker_overlay_only_targets_isolated_worker():
    root = Path(__file__).resolve().parents[2]
    config = yaml.safe_load((root / 'docker-compose.celery-worker.yml').read_text(encoding='utf-8'))

    assert set(config['services']) == {'celery-worker'}
    worker = config['services']['celery-worker']
    assert 'depends_on' not in worker
    assert set(worker['networks']) == {'default', 'python_sandbox'}
    assert worker['environment']['PYTHON_TASK_SANDBOX_URL'] == (
        'http://python-task-sandbox-a01:8777'
    )
    assert worker['environment']['PYTHON_TASK_SANDBOX_TOKEN'].startswith(
        '${PYTHON_TASK_SANDBOX_TOKEN:?'
    )
    assert worker['stop_grace_period'] == '2m'
    assert config['networks']['default'] == {
        'name': 'boostudy_default', 'external': True,
    }
    assert config['networks']['python_sandbox'] == {
        'name': 'boostudy_python_sandbox', 'external': True,
    }


def test_blue_green_deploy_fails_closed_on_orphaned_alembic_history():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )

    assert 'MIGRATION_RECOVERY_ANCHOR' not in script
    assert 'flask db stamp' not in script
    assert 'Migration failed. Traffic was not switched; automatic revision stamping is disabled.' in script
    assert 'flask schema-audit' in script
    assert 'wait_ready "$target"' in script
    promotion = script[script.index('promote_prepared() {'):script.index('finish_deploy() {')]
    assert 'write_nginx_upstream "$PREPARED_TARGET"' in promotion
    assert script.index('run_expand_only_migrations "$target"') < script.index(
        'write_nginx_upstream "$PREPARED_TARGET"'
    )


def test_blue_green_deploy_keeps_traffic_on_current_service_until_readiness():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    preparation = script[script.index('prepare_deploy() {'):script.index('promote_prepared() {')]
    promotion = script[script.index('promote_prepared() {'):script.index('finish_deploy() {')]
    assert 'wait_ready "$target"' in preparation
    assert promotion.index('wait_ready "$PREPARED_TARGET"') < promotion.index(
        'write_nginx_upstream "$PREPARED_TARGET"'
    )


def test_prepare_never_switches_traffic_and_promotion_revalidates_prepared_images():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    prepare_section = script[script.index('prepare_deploy() {'):script.index('promote_prepared() {')]
    promote_section = script[script.index('promote_prepared() {'):script.index('finish_deploy() {')]

    assert 'wait_ready "$target"' in prepare_section
    assert 'write_nginx_upstream' not in prepare_section
    assert 'load_prepared_state' in promote_section
    assert 'EXPECTED_COMMIT_SHA' in promote_section
    assert 'PREPARED_WEB_IMAGE' in promote_section
    assert 'PREPARED_SANDBOX_IMAGE' in promote_section
    assert 'Active slot changed after prepare; refusing promotion.' in promote_section
    assert promote_section.index('wait_ready "$PREPARED_TARGET"') < promote_section.index(
        'write_nginx_upstream "$PREPARED_TARGET"'
    )


def test_manual_slot_switch_commands_are_not_available():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    assert 'switch-blue)' not in script
    assert 'switch-green)' not in script


def test_async_release_workflow_uses_disconnect_safe_runner_and_reconciles_demo_status():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / '.github' / 'workflows' / 'deploy.yml').read_text(encoding='utf-8')

    assert '/usr/local/sbin/boostudy-release-async start deploy' in workflow
    assert '/usr/local/sbin/boostudy-release-async wait' in workflow
    assert 'scp -F "${SSH_CONFIG}" "${GITHUB_WORKSPACE}/scripts/deploy_blue_green.sh"' not in workflow
    assert 'check_status 404 https://demo.boostudy.ru/' in workflow


def test_schema_readiness_cache_is_the_only_web_runtime_exception():
    root = Path(__file__).resolve().parents[2]
    deployer = (root / 'scripts' / 'deploy_blue_green.sh').read_text(encoding='utf-8')
    workflow = (root / '.github' / 'workflows' / 'deploy.yml').read_text(encoding='utf-8')

    assert 'verify_runtime_release' in deployer
    assert 'app/utils/schema_contract.py' in deployer
    assert 'app/tasks/notifications.py' in deployer
    assert 'build_celery_worker_overlay.sh' in deployer
    assert "app/utils/schema_contract\\.py|app/runtime_state\\.py" in workflow
    assert 'exact Worker overlay, task contract, and unchanged single Poller' in workflow


def test_legacy_deploy_test_requirements_path_is_not_a_runtime_change():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    runtime_gate = script[
        script.index('verify_runtime_release() {'):script.index('verify_background_runtime_image() {')
    ]

    assert 'requirements-deploy-tests.txt)' in runtime_gate
    assert 'This legacy root path was moved under tests/' in runtime_gate


def test_coordinated_promotion_updates_worker_beat_before_web_and_rolls_them_back_together():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    promotion = script[script.index('promote_prepared() {'):script.index('finish_deploy() {')]
    rollback = script[script.index('rollback() {'):script.index('status() {')]

    assert promotion.index('apply_background_image "$PREPARED_BACKGROUND_TAG"') < promotion.index(
        'write_nginx_upstream "$PREPARED_TARGET"'
    )
    assert promotion.index('save_last_background_transition') < promotion.index(
        'apply_background_image "$PREPARED_BACKGROUND_TAG"'
    )
    assert 'verify_background_rehearsal_quiescent boostudy-a01-worker-celery-worker-1' in promotion
    assert 'restore_prepared_background' in promotion
    assert 'save_last_background_transition' in promotion
    assert 'docker compose' in script[script.index('background_compose() {'):script.index('verify_background_runtime_image() {')]
    assert 'load_last_background_transition' in rollback
    assert rollback.index('write_nginx_upstream "$previous"') < rollback.index(
        'apply_background_image "$PREPARED_BACKGROUND_BASE_TAG"'
    )
    assert 'verify_prepared_poller_unchanged' in rollback
    assert 'restore the coordinated production bundle' in rollback


def test_release_helper_maintenance_is_atomic_and_preserves_a_recovery_copy():
    root = Path(__file__).resolve().parents[2]
    installer = (root / 'scripts' / 'install_release_helper.sh').read_text(encoding='utf-8')

    assert 'TARGET_FILE="/usr/local/sbin/boostudy-deploy-bluegreen"' in installer
    assert 'scripts/deploy_blue_green.sh' in installer
    assert 'bash -n "$TMP_FILE"' in installer
    assert installer.index('"$TMP_FILE" self-check') < installer.index('mv -f -- "$TMP_FILE" "$TARGET_FILE"')
    assert 'cp -p -- "$TARGET_FILE" "$BACKUP_FILE"' in installer
    assert 'installed_sha256" != "$SOURCE_SHA256' in installer
    assert 'ASYNC_TARGET_FILE="/usr/local/sbin/boostudy-release-async"' in installer
    assert 'Previous async runner preserved at:' in installer


def test_background_rehearsal_is_locked_and_requires_idle_worker_sets():
    root = Path(__file__).resolve().parents[2]
    deployer = (root / 'scripts' / 'deploy_blue_green.sh').read_text(encoding='utf-8')
    async_runner = (root / 'scripts' / 'boostudy_release_async.sh').read_text(encoding='utf-8')
    rehearsal = deployer[deployer.index('background_self_check() {'):deployer.index('promote() {')]

    assert 'verify_background_rehearsal_quiescent' in rehearsal
    assert 'verify_background_rehearsal_quiescent boostudy-a01-worker-celery-worker-1' in rehearsal
    assert 'for action in active reserved scheduled; do' in deployer
    assert 'background-self-check)' in deployer
    assert 'background-self-check' in async_runner
    assert 'TimeoutStartSec=infinity' in async_runner
    assert '--scope' not in async_runner


def test_web_only_release_preserves_the_existing_sandbox_controller_image():
    root = Path(__file__).resolve().parents[2]
    compose = (root / 'docker-compose.bluegreen.yml').read_text(encoding='utf-8')
    script = (root / 'scripts' / 'deploy_blue_green.sh').read_text(encoding='utf-8')

    assert 'PYTHON_TASK_SANDBOX_URL: http://python-task-sandbox-a01:8777' in compose
    assert 'python-task-sandbox-a01:' in compose
    assert 'image: boostudy-python-sandbox-controller:2026-12-a01-v1' in compose
    assert 'compose build "$target_service"' in script
    assert 'compose build python-task-sandbox-a01' not in script
    assert 'ensure_sandbox_token' in script
    assert script.index('    ensure_sandbox_token\n') < script.index('compose build "$target_service"')


def test_deploy_never_prunes_images_after_promotion():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )

    assert 'PRUNE_IMAGES_AFTER_DEPLOY' not in script
    assert 'docker image prune' not in script
    assert 'Automatic image pruning is disabled' in script


def test_worker_overlay_preserves_running_base_and_pollers_are_singleton():
    root = Path(__file__).resolve().parents[2]
    builder = (root / 'scripts' / 'build_celery_worker_overlay.sh').read_text(encoding='utf-8')
    dockerfile = (root / 'ops' / 'compose' / 'production' / 'Dockerfile.celery-worker-overlay').read_text(
        encoding='utf-8'
    )

    assert 'boostudy-a01-worker-celery-worker-1' in builder
    assert 'boostudy-celery-beat-1' in builder
    assert 'boostudy-telegram-poller-1' in builder
    assert 'git -C "$SCRIPT_DIR" rev-parse --show-toplevel' in builder
    assert 'normalize_line_endings "$APP_DIR/app/telegram/polling.py"' in builder
    assert 'container_normalized_sha256 "$POLLER_CONTAINER"' in builder
    assert 'git -C "$APP_DIR" show "$SOURCE_REVISION:app/telegram/polling.py"' not in builder
    assert '"$base_image_id" != "$beat_image_id"' in builder
    assert 'image inspect --format' in builder
    assert 'source_poller_sha" != "$running_poller_sha' in builder
    assert 'source_models_sha" != "$running_models_sha' in builder
    assert '--network=none --pull=false --load' in builder
    assert 'verify_base_layers' in builder
    assert 'verify_overlay_files' in builder
    assert '--compare-contract "$worker_contract"' in builder
    assert 'docker compose' not in builder
    assert ' docker stop ' not in builder

    copied_files = {
        line.split()[-2]
        for line in dockerfile.splitlines()
        if line.startswith('COPY ')
    }
    assert copied_files == {
        'celery_app.py', 'app/__init__.py', 'app/runtime_state.py', 'app/tasks/notifications.py',
        'app/tasks/telegram_daily_digest.py', 'app/tasks/telegram_deadlines.py',
        'app/tasks/telegram_dispatch.py', 'app/tasks/telegram_lesson_reminders.py',
        'app/telegram/notifications.py', 'app/telegram/user_notify.py',
    }
    source_files = builder.split('SOURCE_FILES=(', 1)[1].split(')', 1)[0].split()
    assert set(source_files) == copied_files
    assert 'OVERLAY_FILES=$OVERLAY_FILES' in builder
    assert 'io.oristera.worker-overlay.files="${OVERLAY_FILES}"' in dockerfile
    assert 'ARG BASE_IMAGE=boostudy-celery-worker:212756fa96ead34f8d941329da7a85fec43ed252' in dockerfile
    assert 'io.oristera.worker-overlay.base-image-id' in dockerfile
    assert 'io.oristera.worker-overlay.source-revision' in dockerfile


def test_background_transition_requires_an_idle_lesson_window():
    root = Path(__file__).resolve().parents[2]
    script = (root / 'scripts/deploy_blue_green.sh').read_text(encoding='utf-8')
    guard = script[script.index('verify_no_active_lessons() {'):script.index('restore_prepared_background() {')]
    assert 'boostudy:conn_lease:*' in guard
    assert 'livekit_metrics' in guard
    assert 'verify_no_active_lessons' in guard[guard.index('verify_background_rehearsal_quiescent() {'):]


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


def test_nginx_upstream_write_restores_previous_file_if_validation_fails():
    script = (Path(__file__).resolve().parents[2] / 'scripts' / 'deploy_blue_green.sh').read_text(
        encoding='utf-8'
    )
    upstream_section = script[script.index('write_nginx_upstream() {'):script.index('image_id_for_service() {')]

    assert 'cp -p "$NGINX_UPSTREAM_FILE" "$previous"' in upstream_section
    assert 'if ! $NGINX_TEST_CMD; then' in upstream_section
    assert 'mv -f "$previous" "$NGINX_UPSTREAM_FILE"' in upstream_section


def test_prepare_then_promote_keeps_traffic_stable_until_explicit_promotion(tmp_path):
    root = Path(__file__).resolve().parents[2]
    script = root / 'scripts' / 'deploy_blue_green.sh'
    app = tmp_path / 'app'
    origin = tmp_path / 'origin.git'
    fake_bin = tmp_path / 'bin'
    fake_bin.mkdir()
    app.mkdir()

    def run_git(*args):
        subprocess.run(['git', *args], cwd=app, check=True, capture_output=True, text=True)

    subprocess.run(['git', 'init', '--bare', str(origin)], check=True, capture_output=True)
    run_git('init', '-b', 'codex/test-release')
    run_git('config', 'user.name', 'R-A01 test')
    run_git('config', 'user.email', 'r-a01-test@example.invalid')
    (app / '.gitignore').write_text('.deploy/\n.env\n', encoding='utf-8')
    (app / 'docker-compose.bluegreen.yml').write_text('services: {}\n', encoding='utf-8')
    (app / 'sentinel.txt').write_text('prepared release\n', encoding='utf-8')
    run_git('add', '.gitignore', 'docker-compose.bluegreen.yml', 'sentinel.txt')
    run_git('commit', '-m', 'test: prepare release fixture')
    commit = subprocess.run(
        ['git', 'rev-parse', 'HEAD'], cwd=app, check=True, capture_output=True, text=True
    ).stdout.strip()
    run_git('remote', 'add', 'origin', str(origin))
    run_git('push', '-u', 'origin', 'codex/test-release')

    state_dir = app / '.deploy'
    state_dir.mkdir()
    env_file = app / '.env'
    env_file.write_text(
        'BOT_INTERNAL_TOKEN=test-only\nPYTHON_TASK_SANDBOX_TOKEN=test-only\n',
        encoding='utf-8',
    )
    (state_dir / 'active_color').write_text('blue\n', encoding='utf-8')
    upstream = tmp_path / 'active-upstream.conf'
    upstream.write_text('proxy_pass http://127.0.0.1:8001;\n', encoding='utf-8')
    events = tmp_path / 'events.log'

    def executable(name, body):
        path = fake_bin / name
        path.write_text('#!/bin/sh\nset -eu\n' + body, encoding='utf-8')
        path.chmod(0o755)

    executable(
        'docker',
        "printf '%s\\n' \"$*\" >> \"$EVENT_LOG\"\n"
        "case \"$*\" in\n"
        "  *'ps --filter label=com.docker.compose.service='*) printf 'test-container\\n' ;;\n"
        "  *'ps --quiet'*) printf 'pg-container\\n' ;;\n"
        "  *'ps -q'*) printf 'test-container\\n' ;;\n"
        "  *'network inspect boostudy_production_runtime'*) exit 0 ;;\n"
        "  *'network connect boostudy_production_runtime '*) touch \"$NETWORK_ATTACHED_FILE\" ;;\n"
        "  *'inspect --format {{range $name, $network := .NetworkSettings.Networks}}'*) if [ -f \"$NETWORK_ATTACHED_FILE\" ]; then printf '%s\\n' \"$PRODUCTION_RUNTIME_NETWORK\"; fi ;;\n"
        "  *'image inspect'*) printf 'sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb\\n' ;;\n"
        "  *'inspect --format {{.Id}}|{{.Image}}|{{.Config.Image}}|'*) printf 'test-id|sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa|test:image|%s|running\\n' \"$ACTIVE_REVISION\" ;;\n"
        "  *'inspect --format {{.State.Running}} '*) printf 'true\\n' ;;\n"
        "  *'inspect --format {{.State.Status}} '*) printf 'running\\n' ;;\n"
        "  *'inspect --format {{if .State.Health}}'*) printf 'healthy\\n' ;;\n"
        "  *'index .Config.Labels'*) printf '%s\\n' \"$ACTIVE_REVISION\" ;;\n"
        "  *'inspect --format {{.Config.Image}} pg-container'*) printf 'postgres:17-alpine\\n' ;;\n"
        "  *'inspect --format {{.Config.Image}} '*) printf 'redis:7-alpine\\n' ;;\n"
        "  *'inspect --format {{.Image}} '*) printf 'sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\\n' ;;\n"
        "  *'inspect --format'*) printf 'unknown\\n' ;;\n"
        "  *'inspect '*) exit 0 ;;\n"
        "  *) exit 0 ;;\n"
        "esac\n",
    )
    executable(
        'curl',
        "printf 'curl %s\\n' \"$*\" >> \"$EVENT_LOG\"\n"
        "out=''\n"
        "while [ \"$#\" -gt 0 ]; do\n"
        "  if [ \"$1\" = '-o' ]; then out=$2; shift 2; else shift; fi\n"
        "done\n"
        "[ -z \"$out\" ] || printf '{\\\"status\\\":\\\"READY\\\"}' > \"$out\"\n"
        "printf '200'\n",
    )
    executable(
        'fake-nginx',
        "printf '%s\\n' \"$*\" >> \"$EVENT_LOG\"\n"
        "if [ \"${FAIL_NGINX_TEST:-0}\" = '1' ] && [ \"$1\" = '-t' ]; then exit 1; fi\n",
    )

    env = os.environ.copy()
    env.update({
        'APP_DIR': str(app),
        'ENV_FILE': str(env_file),
        'STATE_DIR': str(state_dir),
        'RELEASE_LOCK_FILE': str(state_dir / 'release.lock'),
        'BRANCH': 'codex/test-release',
        'EXPECTED_COMMIT_SHA': commit,
        'NGINX_UPSTREAM_FILE': str(upstream),
        'NGINX_TEST_CMD': 'fake-nginx -t',
        'NGINX_RELOAD_CMD': 'fake-nginx -s reload',
        'EVENT_LOG': str(events),
        'NETWORK_ATTACHED_FILE': str(tmp_path / 'runtime-network-attached'),
        'PRODUCTION_RUNTIME_NETWORK': 'boostudy_production_runtime',
        'DRAIN_SECONDS': '0',
        'RUN_MIGRATIONS': '0',
        'ACTIVE_REVISION': commit,
        'PATH': str(fake_bin) + os.pathsep + os.environ['PATH'],
    })

    prepared = subprocess.run(
        ['bash', str(script), 'prepare'], cwd=app, env=env, capture_output=True, text=True
    )
    assert prepared.returncode == 0, prepared.stdout + prepared.stderr
    assert 'traffic remains on blue' in prepared.stdout
    assert (state_dir / 'active_color').read_text(encoding='utf-8').strip() == 'blue'
    assert upstream.read_text(encoding='utf-8').strip().endswith(':8001;')
    assert (state_dir / 'prepared_release').stat().st_mode & 0o777 == 0o600
    deployment_events = events.read_text(encoding='utf-8')
    assert deployment_events.index('network connect boostudy_production_runtime boostudy_web_green') < deployment_events.index('http://127.0.0.1:8002/ready')

    upstream.write_text('proxy_pass http://127.0.0.1:8000;\n', encoding='utf-8')
    drifted = subprocess.run(
        ['bash', str(script), 'promote'], cwd=app, env=env, capture_output=True, text=True
    )
    assert drifted.returncode != 0
    assert 'Nginx upstream does not match the recorded active slot' in drifted.stderr
    assert (state_dir / 'active_color').read_text(encoding='utf-8').strip() == 'blue'
    upstream.write_text('proxy_pass http://127.0.0.1:8001;\n', encoding='utf-8')

    env['FAIL_NGINX_TEST'] = '1'
    rejected = subprocess.run(
        ['bash', str(script), 'promote'], cwd=app, env=env, capture_output=True, text=True
    )
    assert rejected.returncode != 0
    assert 'prior upstream file was restored' in rejected.stderr
    assert (state_dir / 'active_color').read_text(encoding='utf-8').strip() == 'blue'
    assert upstream.read_text(encoding='utf-8').strip().endswith(':8001;')
    assert (state_dir / 'prepared_release').exists()

    env.pop('FAIL_NGINX_TEST')
    promoted = subprocess.run(
        ['bash', str(script), 'promote'], cwd=app, env=env, capture_output=True, text=True
    )
    assert promoted.returncode == 0, promoted.stdout + promoted.stderr
    assert (state_dir / 'active_color').read_text(encoding='utf-8').strip() == 'green'
    assert upstream.read_text(encoding='utf-8').strip().endswith(':8002;')
    assert not (state_dir / 'prepared_release').exists()

    rolled_back = subprocess.run(
        ['bash', str(script), 'rollback'], cwd=app, env=env, capture_output=True, text=True
    )
    assert rolled_back.returncode == 0, rolled_back.stdout + rolled_back.stderr
    assert 'Rollback from green to blue' in rolled_back.stdout
    assert 'Waiting for blue readiness' in rolled_back.stdout
    assert (state_dir / 'active_color').read_text(encoding='utf-8').strip() == 'blue'
    assert upstream.read_text(encoding='utf-8').strip().endswith(':8001;')
    assert 'up -d web_blue' not in events.read_text(encoding='utf-8')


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
