import os
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("mode", "label", "current", "pending", "expected", "succeeds"),
    [
        ("rehearsal", "0", "1", "3", "1", True),
        ("promote", "0", "1", "0", "0", True),
        ("promote", "0", "1", "3", None, False),
        ("promote", "0", "0", "3", "0", True),
        ("restore", "<no value>", "0", "3", "1", True),
        ("restore", "0", "1", "3", "0", True),
        ("promote", "unexpected", "1", "0", None, False),
    ],
)
def test_dispatch_policy_is_safe_during_release(mode, label, current, pending, expected, succeeds):
    source = (ROOT / "scripts/deploy_blue_green.sh").read_text(encoding="utf-8")
    function = source[source.index("apply_background_image() {"):source.index("restore_prepared_background() {")]
    mocks = r"""
docker() {
    if [[ "$1 $2" == "image inspect" ]]; then
        if [[ "$*" == *'{{.Id}}'* ]]; then echo image-id; else echo "$LABEL"; fi
    elif [[ "$1 $2" == "exec boostudy-db-1" ]]; then
        echo "$PENDING"
    elif [[ "$1 $2" == "exec boostudy-celery-beat-1" ]]; then
        if [[ "$*" == *printf* ]]; then printf '%s' "$CURRENT"; fi
    else
        return 1
    fi
}
verify_prepared_poller_unchanged() { return 0; }
write_background_override() { echo "OVERRIDE=$2"; }
background_compose_timeout() { return 0; }
wait_background_runtime_image() { return 0; }
"""
    result = subprocess.run(
        ["bash", "-c", mocks + function + '\napply_background_image tag image-id "$MODE"'],
        env={**os.environ, "MODE": mode, "LABEL": label, "CURRENT": current, "PENDING": pending},
        capture_output=True, text=True, check=False,
    )
    assert (result.returncode == 0) is succeeds
    if expected is None:
        assert "OVERRIDE=" not in result.stdout
    else:
        assert f"OVERRIDE={expected}" in result.stdout


def test_policy_is_pinned_to_the_source_image():
    builder = (ROOT / "scripts/build_celery_worker_overlay.sh").read_text(encoding="utf-8")
    dockerfile = (ROOT / "ops/compose/production/Dockerfile.celery-worker-overlay").read_text(encoding="utf-8")
    assert "git" in builder and "TELEGRAM_DELIVERY_DISABLED=$dispatch_disabled" in builder
    assert "io.oristera.worker-overlay.telegram-delivery-disabled" in dockerfile
