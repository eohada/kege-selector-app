import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_web_only_release as release


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo):
    git(repo, "add", ".")
    git(repo, "-c", "user.name=QA", "-c", "user.email=qa@invalid.example", "commit", "-qm", "test")
    return git(repo, "rev-parse", "HEAD")


def put(repo, path, value):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(value)
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
def release_repo(tmp_path):
    git(tmp_path, "init", "-q")
    put(tmp_path, "app/routes/example.py", "value = 1\n")
    base = commit(tmp_path)
    route_hash = put(tmp_path, "app/routes/example.py", "value = 2\n")
    test_hash = put(tmp_path, "tests/qualification/example.py", "print('ORISTERA_RELEASE_QA_PASS')\n")
    manifest = {"schema_version": 1, "base_revision": base, "web_only_files": {"app/routes/example.py": route_hash},
                "qualification": "tests/qualification/example.py", "qualification_sha256": test_hash}
    put(tmp_path, release.MANIFEST, json.dumps(manifest))
    return tmp_path, base, manifest


def test_reviewed_web_only_release_is_accepted(release_repo):
    repo, base, manifest = release_repo
    sha = commit(repo)
    assert release.validate(repo, base, sha) == manifest


@pytest.mark.parametrize("extra", [
    "app/models/example.py", "migrations/versions/new.py", "app/routes/tutor_core.py",
    "scripts/deploy_blue_green.sh", "requirements.txt",
])
def test_unlisted_or_protected_changes_are_rejected(release_repo, extra):
    repo, base, _ = release_repo
    put(repo, extra, "changed\n")
    with pytest.raises(release.ContractError):
        release.validate(repo, base, commit(repo))


def test_changed_test_and_stale_base_are_rejected(release_repo):
    repo, base, manifest = release_repo
    put(repo, manifest["qualification"], "print('different')\n")
    sha = commit(repo)
    with pytest.raises(release.ContractError, match="qualification test"):
        release.validate(repo, base, sha)
    with pytest.raises(release.ContractError, match="manifest"):
        release.validate(repo, sha, base)


def test_no_manifest_is_not_a_web_only_authorization(release_repo):
    repo, base, _ = release_repo
    (repo / release.MANIFEST).unlink()
    assert release.validate(repo, base, commit(repo)) is None
