import os
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import telegram_poller_transition as poller


def state():
    return {
        "schema_version": 1,
        "source_revision": "a" * 40,
        "base_container_id": "b" * 64,
        "base_image": "sha256:" + "c" * 64,
        "base_tag": "boostudy-telegram-poller:previous",
        "candidate_image": "sha256:" + "d" * 64,
        "candidate_tag": "boostudy-telegram-poller:candidate",
        "source_sha256": "e" * 64,
        "runtime_sha256": "1" * 64,
    }


def test_state_is_private_and_rejects_symlinks(tmp_path, monkeypatch):
    monkeypatch.setattr(poller, "STATE_OWNER", os.getuid())
    path = tmp_path / "state.json"
    poller.write_state(path, state())
    assert path.stat().st_mode & 0o077 == 0
    assert poller.read_state(path) == state()
    path.chmod(0o644)
    with pytest.raises(poller.TransitionError):
        poller.read_state(path)
    path.chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(path)
    with pytest.raises(OSError):
        poller.read_state(link)


def test_state_rejects_ambiguous_images(tmp_path, monkeypatch):
    monkeypatch.setattr(poller, "STATE_OWNER", os.getuid())
    record = state()
    record["candidate_image"] = record["base_image"]
    path = tmp_path / "state.json"
    poller.write_state(path, record)
    with pytest.raises(poller.TransitionError):
        poller.read_state(path)


def test_replace_stops_old_before_compose_and_never_starts_with_foreign_poller(monkeypatch, tmp_path):
    events = []
    current = {"id": "b" * 64, "image": state()["base_image"], "status": "running"}
    monkeypatch.setattr(poller, "STATE_DIR", tmp_path)
    monkeypatch.setattr(poller, "container", lambda: current)
    monkeypatch.setattr(poller, "running_pollers", lambda: [poller.CONTAINER] if current["status"] == "running" else [])
    monkeypatch.setattr(poller, "verify_compose_runtime", lambda current: None)

    def command(args, **kwargs):
        events.append(args[:2])
        if args[:2] == ["docker", "stop"]:
            current["status"] = "exited"
        elif args[:2] == ["docker", "compose"]:
            assert current["status"] == "exited"
            current.update(image=state()["candidate_image"], status="running")
        else:
            raise AssertionError(args)

    monkeypatch.setattr(poller, "command", command)
    monkeypatch.setattr(poller, "wait_ready", lambda image, runtime: {"id": "f" * 64, "image": image})
    result = poller.replace(state()["candidate_tag"], state()["candidate_image"],
                            {state()["base_image"], state()["candidate_image"]}, state()["runtime_sha256"])
    assert result["image"] == state()["candidate_image"]
    assert events == [["docker", "stop"], ["docker", "compose"]]
    monkeypatch.setattr(poller, "running_pollers", lambda: ["foreign-poller"])
    with pytest.raises(poller.TransitionError):
        poller.replace(state()["base_tag"], state()["base_image"], {state()["candidate_image"]}, state()["runtime_sha256"])
    assert len(events) == 2


def test_failed_switch_restores_original_and_reports_failure(monkeypatch):
    record = state()
    calls = []
    monkeypatch.setattr(poller, "read_state", lambda path: record)
    monkeypatch.setattr(poller, "verify_images", lambda data: None)

    def replace(tag, image, allowed, runtime):
        calls.append(image)
        if image == record["candidate_image"]:
            raise poller.TransitionError("startup failed")
        return {"id": "f" * 64}

    monkeypatch.setattr(poller, "replace", replace)
    with pytest.raises(poller.TransitionError, match="previous image was restored"):
        poller.switch("unused", "candidate")
    assert calls == [record["candidate_image"], record["base_image"]]


def test_recovery_failure_preserves_state(monkeypatch):
    monkeypatch.setattr(poller, "read_state", lambda path: state())
    monkeypatch.setattr(poller, "verify_images", lambda data: None)
    monkeypatch.setattr(poller, "replace", lambda *args: (_ for _ in ()).throw(poller.TransitionError()))
    with pytest.raises(poller.TransitionError, match="saved transition state"):
        poller.switch("unused", "candidate")


def test_release_writes_recovery_state_before_runtime_changes():
    script = (ROOT / "scripts/deploy_blue_green.sh").read_text()
    promotion = script[script.index("promote_prepared() {"):script.index("finish_deploy() {")]
    assert promotion.index("save_pending_poller_transition") < promotion.index("apply_background_image")
    assert promotion.index("switch_prepared_poller candidate") < promotion.index('write_nginx_upstream "$PREPARED_TARGET"')
    assert "recover_pending_poller_transition" in script
    assert 'switch_prepared_poller base "$LAST_POLLER_FILE"' in script
