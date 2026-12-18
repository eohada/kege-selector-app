import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from qualify_staged_release import schema_hash
from verify_staged_release import REQUIRED_CHECKS, read_attestation


SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64


def qualification():
    return {
        "schema_version": 1,
        "status": "PASS",
        "source_revision": SHA,
        "target_color": "green",
        "web_image_id": IMAGE,
        "schema_revision": "time_engine_recurring_fold_20261126",
        "schema_sha256": "c" * 64,
        "board_worker_image_id": "sha256:" + "d" * 64,
        "checks": dict.fromkeys(REQUIRED_CHECKS, True),
    }


def write_record(directory, record):
    directory.mkdir(mode=0o700, exist_ok=True)
    path = directory / (SHA + ".json")
    path.write_text(json.dumps(record))
    path.chmod(0o600)
    return path


def test_qualification_requires_protected_exact_identity(tmp_path):
    directory = tmp_path / "qualified"
    write_record(directory, qualification())
    assert read_attestation(directory, SHA, "green", owner=os.getuid())["web_image_id"] == IMAGE
    with pytest.raises(ValueError):
        read_attestation(directory, SHA, "blue", owner=os.getuid())
    directory.chmod(0o755)
    with pytest.raises(ValueError):
        read_attestation(directory, SHA, "green", owner=os.getuid())


def test_qualification_rejects_missing_checks_and_symlinks(tmp_path):
    directory = tmp_path / "qualified"
    record = qualification()
    record["checks"].pop("protected_runtime_denied")
    path = write_record(directory, record)
    with pytest.raises(ValueError):
        read_attestation(directory, SHA, "green", owner=os.getuid())
    path.unlink()
    path.symlink_to(tmp_path / "other")
    with pytest.raises(OSError):
        read_attestation(directory, SHA, "green", owner=os.getuid())


def test_schema_hash_ignores_only_pg_dump_restriction_keys():
    first = b"\\restrict abc\nCREATE TABLE x (id int);\n\\unrestrict abc\n"
    second = b"\\restrict xyz\nCREATE TABLE x (id int);\n\\unrestrict xyz\n"
    assert schema_hash(first) == schema_hash(second)
    assert schema_hash(first) != schema_hash(second.replace(b"int", b"text"))


def test_staged_release_cannot_run_migrations():
    result = subprocess.run(
        ["bash", str(ROOT / "scripts/boostudy_release_async.sh"), "start", "deploy",
         "--sha", SHA, "--branch", "test", "--require-staged", "--run-migrations"],
        capture_output=True, text=True,
    )
    assert result.returncode == 2
    assert "migration-free" in result.stderr
