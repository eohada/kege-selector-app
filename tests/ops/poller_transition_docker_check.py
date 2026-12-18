#!/usr/bin/env python3
"""Opt-in isolated Docker rehearsal. No production environment or network is attached."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import telegram_poller_transition as poller


def run(*args, cwd=None, check=True):
    return subprocess.run(args, cwd=cwd, capture_output=True, check=check, timeout=600)


@unittest.skipUnless(os.environ.get("ORISTERA_RUN_DOCKER_POLLER_TEST") == "1", "opt-in Docker rehearsal")
class PollerTransitionDockerCheck(unittest.TestCase):
    def test_isolated_switch_and_recovery(self):
        base = os.environ["ORISTERA_QA_POLLER_BASE"]
        self.assertRegex(base, r"^boostudy-telegram-poller:[A-Za-z0-9._-]+$")
        suffix = uuid.uuid4().hex[:12]
        project = "oristera-qa-poller-" + suffix
        name = project + "-1"
        candidate = None
        with tempfile.TemporaryDirectory(prefix="oristera-poller-rehearsal-") as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            for path in ("app/telegram/polling.py", "scripts/build_telegram_poller_image.sh",
                         "ops/compose/production/telegram-poller.Dockerfile"):
                destination = source / path
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / path, destination)
            with (source / "app/telegram/polling.py").open("a") as stream:
                stream.write("\n# Isolated transition rehearsal " + suffix + "\n")
            run("git", "init", "-q", cwd=source)
            run("git", "add", ".", cwd=source)
            run("git", "-c", "user.name=ORISTERA QA", "-c", "user.email=qa@invalid.example",
                "commit", "-qm", "test: isolated poller transition", cwd=source)
            sha = run("git", "rev-parse", "HEAD", cwd=source).stdout.decode().strip()
            compose = root / "compose.json"
            compose.write_text(json.dumps({
                "services": {"telegram-poller": {
                    "image": base, "container_name": name,
                    "command": ["python", "-c", "import time; print('Application started', flush=True); time.sleep(600)"],
                    "environment": {"TELEGRAM_POLLING_DROP_PENDING_UPDATES": "false",
                                    "TELEGRAM_INLINE_DISPATCHER_ENABLED": "false"},
                    "cpus": 0.25, "mem_limit": "256m", "memswap_limit": "256m",
                    "pids_limit": 128, "restart": "no",
                }},
                "networks": {"default": {"internal": True}},
            }))
            compose_args = ("docker", "compose", "--project-name", project,
                            "--project-directory", str(root), "-f", str(compose))
            state_path = root / "transition.json"
            candidate = "boostudy-telegram-poller:r-a09.2-" + sha[:12]
            self.assertNotEqual(run("docker", "image", "inspect", candidate, check=False).returncode, 0)
            def scoped_pollers():
                return poller.docker("ps", "--filter", "label=com.docker.compose.service=telegram-poller",
                                     "--filter", "label=com.docker.compose.project=" + project,
                                     "--format", "{{.Names}}").splitlines()
            with patch.multiple(poller, ROOT=source, COMPOSE=compose, STATE_DIR=root,
                                STATE_OWNER=os.getuid(), CONTAINER=name, PROJECT=project,
                                running_pollers=scoped_pollers):
                try:
                    run(*compose_args, "up", "--no-deps", "-d", "telegram-poller")
                    self.assertEqual(poller.prepare(sha, state_path), "PREPARED")
                    record = poller.read_state(state_path)
                    original = record["base_image"]
                    self.assertEqual(poller.switch(state_path, "candidate"), poller.verify_singleton()["id"])
                    self.assertEqual(poller.verify_singleton()["image"], record["candidate_image"])
                    self.assertEqual(poller.switch(state_path, "base"), poller.verify_singleton()["id"])
                    self.assertEqual(poller.verify_singleton()["image"], original)
                    real_wait = poller.wait_ready
                    def fail_candidate(image, runtime):
                        if image == record["candidate_image"]:
                            raise poller.TransitionError("Synthetic startup failure.")
                        return real_wait(image, runtime)
                    with patch.object(poller, "wait_ready", side_effect=fail_candidate):
                        with self.assertRaises(poller.TransitionError):
                            poller.switch(state_path, "candidate")
                    self.assertEqual(poller.verify_singleton()["image"], original)
                    self.assertEqual(scoped_pollers(), [name])
                finally:
                    run(*compose_args, "down", "--remove-orphans", check=False)
                    image = run("docker", "image", "inspect", "--format",
                                '{{ index .Config.Labels "org.opencontainers.image.revision" }}',
                                candidate, check=False)
                    if image.returncode == 0 and image.stdout.decode().strip() == sha:
                        run("docker", "image", "rm", candidate, check=False)


if __name__ == "__main__":
    unittest.main()
