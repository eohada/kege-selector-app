import os
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from release_lifecycle import Lifecycle, LifecycleError


SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64
SCHEMA_HASH = "c" * 64


def qualified(tmp_path):
    lifecycle = Lifecycle(tmp_path / "lifecycle", owner=os.getuid())
    lifecycle.update(SHA, "begin", branch="codex/release")
    lifecycle.update(SHA, "BUILT", image=IMAGE)
    lifecycle.update(SHA, "STAGING")
    lifecycle.update(SHA, "TESTING")
    lifecycle.update(SHA, "READY_FOR_ACCEPTANCE", schema="revision_1", schema_hash=SCHEMA_HASH)
    return lifecycle


def test_acceptance_and_exact_artifact_are_required(tmp_path):
    lifecycle = qualified(tmp_path)
    with pytest.raises(LifecycleError):
        lifecycle.update(SHA, "READY_FOR_PRODUCTION", image=IMAGE, schema_hash=SCHEMA_HASH)
    with pytest.raises(LifecycleError):
        lifecycle.update(SHA, "accept", scope="product")
    lifecycle.update(SHA, "accept", scope="infrastructure", reference="R-A09.2-owner")
    with pytest.raises(LifecycleError):
        lifecycle.update(SHA, "READY_FOR_PRODUCTION", image="sha256:" + "d" * 64, schema_hash=SCHEMA_HASH)
    lifecycle.update(SHA, "READY_FOR_PRODUCTION", image=IMAGE, schema_hash=SCHEMA_HASH)
    lifecycle.update(SHA, "READY_FOR_PRODUCTION", image=IMAGE, schema_hash=SCHEMA_HASH)
    lifecycle.update(SHA, "DEPLOYING")
    lifecycle.update(SHA, "ACTIVE")
    result = lifecycle.update(SHA, "ROLLED_BACK")
    assert [event["state"] for event in result["events"]] == [
        "CREATED", "BUILT", "STAGING", "TESTING", "READY_FOR_ACCEPTANCE", "ACCEPTED",
        "READY_FOR_PRODUCTION", "DEPLOYING", "ACTIVE", "ROLLED_BACK",
    ]
    assert (tmp_path / "lifecycle" / (SHA + ".json")).stat().st_mode & 0o077 == 0


def test_failed_attempt_can_be_requalified_without_losing_history(tmp_path):
    lifecycle = qualified(tmp_path)
    lifecycle.update(SHA, "FAILED", reason="schema-changed")
    lifecycle.update(SHA, "begin", branch="codex/release")
    assert lifecycle.update(SHA, "status")["state"] == "CREATED"
    assert (tmp_path / "lifecycle" / (SHA + ".json")).read_text().count('"schema-changed"') == 1


def test_interrupted_qualification_is_recorded_before_retry(tmp_path):
    lifecycle = Lifecycle(tmp_path / "lifecycle")
    lifecycle.update(SHA, "begin", branch="codex/release")
    lifecycle.update(SHA, "BUILT", image=IMAGE)
    lifecycle.update(SHA, "begin", branch="codex/release")
    assert lifecycle.update(SHA, "status")["state"] == "CREATED"
    assert "qualification-interrupted" in (tmp_path / "lifecycle" / (SHA + ".json")).read_text()


def test_rejects_unprotected_records_and_skipped_states(tmp_path):
    lifecycle = qualified(tmp_path)
    with pytest.raises(LifecycleError):
        lifecycle.update(SHA, "ACTIVE")
    path = tmp_path / "lifecycle" / (SHA + ".json")
    path.chmod(0o644)
    with pytest.raises(LifecycleError):
        lifecycle.update(SHA, "status")
    path.unlink()
    path.symlink_to(tmp_path / "elsewhere")
    with pytest.raises(OSError):
        lifecycle.update(SHA, "status")
