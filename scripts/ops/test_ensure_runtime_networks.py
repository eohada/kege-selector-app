from __future__ import annotations

import subprocess
import unittest
from collections import deque

from ensure_runtime_networks import ensure_network


class RuntimeNetworkTests(unittest.TestCase):
    def test_creates_missing_private_network_and_verifies_it(self) -> None:
        results = deque(
            (
                subprocess.CompletedProcess([], 1, "", "missing"),
                subprocess.CompletedProcess([], 0, "network-id\n", ""),
                subprocess.CompletedProcess([], 0, "bridge|true\n", ""),
            )
        )
        calls: list[list[str]] = []

        def run(command, **_kwargs):
            calls.append(command)
            return results.popleft()

        self.assertEqual(ensure_network("boostudy_admin_runtime", run), "created")
        self.assertEqual(calls[1], ["docker", "network", "create", "--driver", "bridge", "--internal", "boostudy_admin_runtime"])

    def test_refuses_an_existing_non_internal_network(self) -> None:
        calls = 0

        def run(_command, **_kwargs):
            nonlocal calls
            calls += 1
            return subprocess.CompletedProcess([], 0, "bridge|false\n", "")

        with self.assertRaises(RuntimeError):
            ensure_network("boostudy_production_runtime", run)
        self.assertEqual(calls, 1)

    def test_accepts_an_existing_private_network_without_recreating_it(self) -> None:
        calls = 0

        def run(_command, **_kwargs):
            nonlocal calls
            calls += 1
            return subprocess.CompletedProcess([], 0, "bridge|true\n", "")

        self.assertEqual(ensure_network("boostudy_sandbox_runtime", run), "verified")
        self.assertEqual(calls, 1)

    def test_rejects_unmanaged_network_name(self) -> None:
        with self.assertRaises(ValueError):
            ensure_network("boostudy_default", lambda *_args, **_kwargs: None)


if __name__ == "__main__":
    unittest.main()
