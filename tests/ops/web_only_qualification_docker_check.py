#!/usr/bin/env python3
"""Rehearse Web-only qualification using a disposable Git remote and synthetic data."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import qualify_staged_release as qualify
import validate_web_only_release as contract


def run(*args, cwd=None, check=True):
    return subprocess.run(args, cwd=cwd, capture_output=True, check=check, timeout=600)


def git(repo, *args):
    return run("git", "-C", str(repo), *args).stdout.decode().strip()


def put(repo, path, data):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


@unittest.skipUnless(os.environ.get("ORISTERA_RUN_DOCKER_WEB_TEST") == "1", "opt-in Docker rehearsal")
class WebOnlyQualificationDockerCheck(unittest.TestCase):
    def test_isolated_web_contract(self):
        qualify.check_host()
        color = (qualify.STATE / "active_color").read_text().strip()
        base = qualify.docker("inspect", "--format", '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                              "boostudy_web_" + color)
        original = qualify.CHECKOUT
        image_tag = None
        sha = None
        with tempfile.TemporaryDirectory(prefix="oristera-web-contract-") as directory:
            root = Path(directory)
            repo = root / "repo"
            remote = root / "remote.git"
            run("git", "init", "--bare", "-q", str(remote))
            run("git", "clone", "--shared", "--no-checkout", "-q", str(original), str(repo))
            git(repo, "remote", "set-url", "origin", str(remote))
            git(repo, "checkout", "-q", "--detach", base)
            git(repo, "switch", "-q", "-c", "oristera-qa")
            path = "app/api/routes.py"
            original_bytes = (repo / path).read_bytes()
            route_hash = put(repo, path, original_bytes + ("\n# QA " + uuid.uuid4().hex + "\n").encode())
            test_path = "tests/qualification/qa_probe.py"
            test_hash = put(repo, test_path, b"import urllib.request\n"
                            b"assert urllib.request.urlopen('http://127.0.0.1:9000/health',timeout=10).status==200\n"
                            b"print('ORISTERA_RELEASE_QA_PASS')\n")
            manifest = {"schema_version": 1, "base_revision": base, "web_only_files": {path: route_hash},
                        "qualification": test_path, "qualification_sha256": test_hash}
            put(repo, contract.MANIFEST, json.dumps(manifest).encode())
            git(repo, "add", ".")
            git(repo, "-c", "user.name=ORISTERA QA", "-c", "user.email=qa@invalid.example",
                "commit", "-qm", "test: isolated Web-only contract")
            sha = git(repo, "rev-parse", "HEAD")
            git(repo, "push", "-q", "origin", "HEAD:refs/heads/oristera-qa")
            image_tag = "boostudy-staged-web:" + sha
            self.assertNotEqual(run("docker", "image", "inspect", image_tag, check=False).returncode, 0)
            work = root / "work"
            work.mkdir()
            try:
                qualify.CHECKOUT = repo
                target, actual_base = qualify.export_source(sha, "oristera-qa", work / "source")
                self.assertEqual(actual_base, base)
                validated = contract.validate(repo, base, sha)
                self.assertEqual(validated, manifest)
                background = qualify.qualify_web_contract(work / "source")
                revision = qualify.source_sql("SELECT version_num FROM alembic_version ORDER BY version_num")
                dump = qualify.schema_dump()
                fingerprint = qualify.schema_hash(dump)
                image = qualify.build_image(sha, target, work, validated)
                qualify.check_host()
                qualify.isolated_test(image, revision, dump, work, uuid.uuid4().hex[:16], validated)
                self.assertEqual(qualify.schema_hash(qualify.schema_dump()), fingerprint)
                self.assertEqual(qualify.qualify_web_contract(work / "source"), background)
            finally:
                qualify.CHECKOUT = original
                if image_tag:
                    identity = run("docker", "image", "inspect", "--format",
                                   '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                                   image_tag, check=False)
                    if identity.returncode == 0 and identity.stdout.decode().strip() == sha:
                        run("docker", "image", "rm", image_tag, check=False)


if __name__ == "__main__":
    unittest.main()
